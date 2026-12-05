# { "Depends": "py-genlayer:1jb45aa8ynh2a9c9xn3b7qqh8sm5q93hwfp7jqmwsfhh8jpz09h6" }
"""
Verdict — an on-chain dispute judge (GenLayer Intelligent Contract).

Anyone can submit a dispute: a short title plus the two sides' cases
(Party A vs Party B). Anyone can then ask the contract to rule on it.
The ruling is produced by an LLM acting as an impartial adjudicator,
and it only lands on-chain after independent validators re-run the same
judgement and agree with it under the Equivalence Principle.

Why this is an *intelligent* contract (and not a plain key-value store):
  * The outcome of resolve_dispute() cannot be computed deterministically.
    It depends on an LLM reading two free-text cases and weighing them.
  * Consensus is reached with a custom leader/validator pair
    (gl.vm.run_nondet_unsafe): the leader judges, each validator judges
    again independently, and the ruling is accepted only when the
    validators' verdict matches the leader's on the fields that matter
    (winner exactly, confidence within a tolerance, reasoning present).
  * Free-text reasoning is deliberately *not* compared word-for-word:
    two correct rulings can be phrased differently, and the Equivalence
    Principle is what makes that safe instead of a consensus failure.

Design notes:
  * Non-deterministic calls never touch storage directly. resolve_dispute()
    copies the dispute's fields into plain local variables first, and the
    leader/validator closures only ever see those locals.
  * Dispute ids are assigned by the contract ("V-1", "V-2", ...) so ids
    can never collide or be squatted.
  * Input sizes are capped so a dispute can never bloat storage or make
    the judge's prompt unusably long.
"""

import json
from dataclasses import dataclass

from genlayer import *


# Maximum input sizes (characters). Keeps storage small and the
# adjudication prompt within a useful length.
MAX_TITLE_LEN = 200
MAX_PARTY_LEN = 100
MAX_CASE_LEN = 3000


def _parse_llm_json(raw):
    """Best-effort parse of an LLM answer into a dict.

    Accepts a dict already (what exec_prompt returns with
    response_format="json"), a clean JSON string, JSON wrapped in
    ``` fences, or JSON embedded in a short preamble. Raises on
    anything that is not recoverable JSON.
    """
    if isinstance(raw, dict):
        return raw
    text = str(raw).strip()
    text = text.replace("```json", "").replace("```", "").strip()
    start = text.find("{")
    end = text.rfind("}") + 1
    if start >= 0 and end > start:
        text = text[start:end]
    return json.loads(text)


def _normalize_winner(value) -> str:
    """Normalise the LLM's winner field to "A", "B" or "tie".

    Tolerates the phrasings an LLM commonly returns ("Party A", "a",
    "Draw", ...) and rejects anything else, so a malformed ruling can
    never be stored.
    """
    text = str(value).strip().upper()
    if text in ("A", "PARTY A", "SIDE A", "CLAIMANT"):
        return "A"
    if text in ("B", "PARTY B", "SIDE B", "RESPONDENT"):
        return "B"
    if text in ("TIE", "DRAW", "NEITHER", "EQUAL", "NO WINNER"):
        return "tie"
    raise gl.vm.UserError("LLM ruling has an invalid winner")


@allow_storage
@dataclass
class Dispute:
    id: str
    title: str
    party_a: str
    party_b: str
    case_a: str
    case_b: str
    status: str  # "open" or "ruled"
    winner: str  # "" while open, then "A", "B" or "tie"
    reasoning: str  # "" while open, then the judge's reasoning
    confidence: u256  # 0 while open, then 0-100
    submitter: str  # hex address of the account that filed the dispute


class Verdict(gl.Contract):
    disputes: TreeMap[str, Dispute]
    total_disputes: u256

    def __init__(self):
        self.disputes = TreeMap()
        self.total_disputes = u256(0)

    # ── Filing ──────────────────────────────────────────────────────────────

    @gl.public.write
    def submit_dispute(
        self,
        title: str,
        party_a: str,
        party_b: str,
        case_a: str,
        case_b: str,
    ) -> str:
        """File a new dispute and return its id ("V-1", "V-2", ...).

        The dispute starts "open". It can be ruled on by anyone calling
        resolve_dispute() with this id.
        """
        if not title.strip():
            raise gl.vm.UserError("Dispute needs a title")
        if not party_a.strip() or not party_b.strip():
            raise gl.vm.UserError("Dispute needs both parties named")
        if not case_a.strip() or not case_b.strip():
            raise gl.vm.UserError("Dispute needs both sides' cases")
        if len(title) > MAX_TITLE_LEN:
            raise gl.vm.UserError("Title is too long")
        if len(party_a) > MAX_PARTY_LEN or len(party_b) > MAX_PARTY_LEN:
            raise gl.vm.UserError("Party name is too long")
        if len(case_a) > MAX_CASE_LEN or len(case_b) > MAX_CASE_LEN:
            raise gl.vm.UserError("Case text is too long")

        self.total_disputes = u256(int(self.total_disputes) + 1)
        dispute_id = "V-" + str(int(self.total_disputes))

        dispute = Dispute(
            id=dispute_id,
            title=title,
            party_a=party_a,
            party_b=party_b,
            case_a=case_a,
            case_b=case_b,
            status="open",
            winner="",
            reasoning="",
            confidence=u256(0),
            submitter=gl.message.sender_address.as_hex,
        )
        self.disputes[dispute_id] = dispute
        return dispute_id

    # ── Adjudication ────────────────────────────────────────────────────────

    @gl.public.write
    def resolve_dispute(self, dispute_id: str) -> dict:
        """Ask the LLM judge to rule on an open dispute.

        Runs the adjudication as a leader/validator pair under the
        Equivalence Principle and stores the agreed ruling on the
        dispute. Returns the ruling:
        {"winner": "A" | "B" | "tie", "reasoning": str, "confidence": int}
        """
        if dispute_id not in self.disputes:
            raise gl.vm.UserError("Dispute does not exist")
        dispute = self.disputes[dispute_id]
        if dispute.status != "open":
            raise gl.vm.UserError("Dispute already ruled")

        # Copy everything the judge needs into plain locals first.
        # Non-deterministic closures may not read contract storage.
        title = dispute.title
        party_a = dispute.party_a
        party_b = dispute.party_b
        case_a = dispute.case_a
        case_b = dispute.case_b

        prompt = f"""You are Verdict, an impartial adjudicator for a decentralised dispute court. Two parties disagree and you must decide, on the balance of the evidence, whose case is stronger.

DISPUTE: {title}

PARTY A ({party_a}) argues:
{case_a}

PARTY B ({party_b}) argues:
{case_b}

Judge only on the substance of the arguments and the evidence each side cites. Do not favour either side for style, length or politeness. If neither side's case is stronger, say so.

Respond with ONLY this JSON object, nothing else:
{{
    "winner": "A" or "B" or "tie",
    "reasoning": "two to four sentences explaining the decisive points",
    "confidence": an integer from 0 to 100
}}
"winner" is "A" when Party A's case is stronger, "B" when Party B's case is stronger, and "tie" when neither side is stronger. "confidence" is how confident you are in that winner.
"""

        def leader_fn() -> dict:
            raw = gl.nondet.exec_prompt(prompt, response_format="json")
            ruling = _parse_llm_json(raw)
            winner = _normalize_winner(ruling.get("winner", ""))
            try:
                confidence = int(ruling.get("confidence", 50))
            except Exception:
                raise gl.vm.UserError("LLM ruling has an invalid confidence")
            if confidence < 0:
                confidence = 0
            if confidence > 100:
                confidence = 100
            reasoning = str(ruling.get("reasoning", "")).strip()
            if not reasoning:
                raise gl.vm.UserError("LLM ruling has no reasoning")
            return {
                "winner": winner,
                "reasoning": reasoning,
                "confidence": confidence,
            }

        def validator_fn(leader_result) -> bool:
            # A leader that errored produces no Return: reject it, so the
            # transaction fails and the dispute stays open for a retry.
            if not isinstance(leader_result, gl.vm.Return):
                return False
            leader_ruling = leader_result.calldata
            if not isinstance(leader_ruling, dict):
                return False
            if leader_ruling.get("winner") not in ("A", "B", "tie"):
                return False
            # Judge again, independently, and compare only what must agree:
            # the winner must match exactly, confidence must be close, and
            # both rulings must carry reasoning. The wording of the
            # reasoning itself is allowed to differ.
            try:
                own_ruling = leader_fn()
            except Exception:
                return False
            if own_ruling.get("winner") != leader_ruling.get("winner"):
                return False
            try:
                gap = abs(
                    int(own_ruling.get("confidence", 0))
                    - int(leader_ruling.get("confidence", 0))
                )
            except Exception:
                return False
            if gap > 15:
                return False
            if not leader_ruling.get("reasoning"):
                return False
            if not own_ruling.get("reasoning"):
                return False
            return True

        ruling = gl.vm.run_nondet_unsafe(leader_fn, validator_fn)

        dispute.status = "ruled"
        dispute.winner = ruling["winner"]
        dispute.reasoning = ruling["reasoning"]
        dispute.confidence = u256(int(ruling["confidence"]))
        return ruling

    # ── Reading ─────────────────────────────────────────────────────────────

    @gl.public.view
    def get_dispute(self, dispute_id: str) -> Dispute:
        """Return one dispute (open or ruled) by id."""
        if dispute_id not in self.disputes:
            raise gl.vm.UserError("Dispute does not exist")
        return self.disputes[dispute_id]

    @gl.public.view
    def get_ruling(self, dispute_id: str) -> dict:
        """Return just the ruling of a dispute: status, winner, reasoning
        and confidence. The winner is "" while the dispute is still open.
        """
        if dispute_id not in self.disputes:
            raise gl.vm.UserError("Dispute does not exist")
        dispute = self.disputes[dispute_id]
        return {
            "status": dispute.status,
            "winner": dispute.winner,
            "reasoning": dispute.reasoning,
            "confidence": int(dispute.confidence),
        }

    @gl.public.view
    def list_disputes(self) -> dict:
        """Return every dispute, keyed by id."""
        return {k: v for k, v in self.disputes.items()}

    @gl.public.view
    def get_total_disputes(self) -> int:
        """Return how many disputes have ever been filed."""
        return int(self.total_disputes)
