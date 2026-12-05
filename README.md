# Verdict — an on-chain dispute judge

A GenLayer Intelligent Contract that settles two-party disputes with an
LLM acting as an impartial adjudicator, under validator consensus.

Anyone files a dispute (title + Party A's case + Party B's case); anyone
can ask the contract to rule on it. The ruling — winner, reasoning and a
confidence score — is written on-chain only after independent validators
re-run the same judgement and agree with it.

## Why this is a real Intelligent Contract

- The outcome of `resolve_dispute()` cannot be computed
  deterministically: it depends on an LLM reading two free-text cases
  and weighing them.
- Consensus uses a custom leader/validator pair
  (`gl.vm.run_nondet_unsafe`, the Equivalence Principle): the leader
  judges, each validator judges again independently, and the ruling is
  accepted only when the validators' verdict matches the leader's on
  the fields that matter — winner exactly, confidence within 15 points,
  reasoning present on both sides. The wording of the reasoning is
  deliberately *not* compared word-for-word: two correct rulings can be
  phrased differently, and the Equivalence Principle is what makes that
  safe instead of a consensus failure.
- Non-deterministic calls never touch storage directly:
  `resolve_dispute()` copies the dispute's fields into plain local
  variables first; the leader/validator closures only ever see those.
- Dispute ids are assigned by the contract (`V-1`, `V-2`, ...) so ids
  can never collide, and input sizes are capped (title 200, party names
  100, each case 3,000 characters).

## Methods

Write:

| Method | What it does |
| --- | --- |
| `submit_dispute(title, party_a, party_b, case_a, case_b) -> str` | File a dispute, returns its id |
| `resolve_dispute(dispute_id) -> dict` | LLM-judge an open dispute, stores and returns the ruling `{winner, reasoning, confidence}` |

View:

| Method | What it does |
| --- | --- |
| `get_dispute(dispute_id) -> Dispute` | One dispute, open or ruled |
| `get_ruling(dispute_id) -> dict` | Just the ruling: `{status, winner, reasoning, confidence}` |
| `list_disputes() -> dict` | Every dispute, keyed by id |
| `get_total_disputes() -> int` | How many disputes were ever filed |

`winner` is `"A"`, `"B"` or `"tie"` (empty while the dispute is open).
`confidence` is 0–100.

## Deploy (GenLayer Studio, local network — free, no gas)

The Studio local network is gasless and runs full GenVM execution with
real validator consensus, including LLM calls — no testnet GEN needed.

1. Open https://studio.genlayer.com and make sure the network selector
   is on the **Local** Studio network (chain 61999).
2. Paste the contents of `verdict.py` into the editor (or upload the file).
3. Click **Compile** — it must compile with no errors.
4. Click **Deploy (Local)**. The local network uses Studio's built-in
   account, so there is no MetaMask popup and no gas.
5. Note the **contract address** and the **deploy transaction hash**.
6. Try it in Studio: call `submit_dispute` with a sample dispute, then
   `resolve_dispute` with the returned id and watch the validator panel
   — each validator independently re-judges and compares — then check
   `get_ruling` for the stored verdict.
7. Submit the work on the GenLayer Portal (My Submissions → Resubmit):
   repository URL, contract address, network (Studio local), deploy tx.

### Why not Bradbury testnet?

The official Bradbury faucet
(https://testnet-faucet.genlayer.foundation) requires at least 0.01 ETH
on Ethereum mainnet in the claiming wallet, and this wallet holds far
less. An alternative Caldera faucet URL is mentioned in community
tutorials but its requirements could not be verified. The Studio local
network is the free path, and it is also the deploy target the Portal's
own Builder journey describes.

## Validation (done before this repo was published)

- `python -m py_compile verdict.py` — passes.
- `genvm-lint check verdict.py` (genlayer-py v0.18, genvm-linter
  0.11.1) — **lint passed (3 checks), validation passed**,
  6 methods (4 view, 2 write). The first lint run failed on bare
  `raise Exception(...)` — fixed by raising `gl.vm.UserError(...)`
  instead — and on the equivalence-principle call not being recognised
  through an import alias — fixed by calling `gl.vm.run_nondet_unsafe`
  directly.
- Direct-mode tests (genlayer-test v0.29, in-memory GenVM, LLM mocked):
  **9 passed** — submit/list/get, ruling before resolve, resolve with a
  mocked LLM verdict (winner A and tie cases), double-resolve and
  missing-dispute reverts, input validation reverts.

## Background

Built as a resubmission after the first Builder contribution
("First Intelligent Contract deploy: Storage (storage.py)") was rejected
by the GenLayer stewards: that contract only read/wrote a string (no
intelligent behaviour) and the linked repository did not match the
deployment. This repo contains only this contract and this README, so
the repository matches the deployment exactly.

MIT licensed. Author: Sugar (Nopnop15), GenLayer Portal participant 63366.
