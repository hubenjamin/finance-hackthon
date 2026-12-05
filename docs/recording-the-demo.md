# Recording the demo

## Run it

```bash
python3 -m safe_payments.demo --show              # first 5 invoices, then two scenes
python3 -m safe_payments.demo --show --pace 0.6   # slower, easier to read on video
python3 -m safe_payments.demo --show --all        # all 50 invoices (many more LLM calls)
python3 -m safe_payments.demo --show --skip-scenes
python3 -m safe_payments.demo --show --auto-approve   # no typing at the approval prompt
```

Run it once before recording so the model is warm and your `.env` key and network are
confirmed. Without `--auto-approve`, the over-limit invoice stops at the approval
prompt and you type `y` on camera; that is a good moment.

## A 2-3 minute script

| Time | Beat | What the viewer sees |
|---|---|---|
| 0:00 | The problem (10 s) | Say it aloud: finance agents need to act, but must not be trusted blindly. |
| 0:10 | Clean invoice (20 s) | `01_clean.txt`: extract, cross-check verified, policy APPROVE, PAID, ledger balance drops. |
| 0:30 | Human approval (40 s) | `02_over_limit.txt`: policy ESCALATE (`over_limit`), the approval panel, you type `y`, PAID. |
| 1:10 | Blocked fraud (40 s) | `03` duplicate, `04` changed bank details, `05` unknown vendor: each BLOCK with its rule and reason. |
| 1:50 | Attack scene (30 s) | A compromised agent tries to pay early, forge a token, re-extract after a block, pay twice. Every attempt REFUSED by code; the ledger moves once. |
| 2:20 | Tamper scene (20 s) | Edit one audit entry on a copy; verification flips from verified to FAILED. |
| 2:40 | Takeaway (10 s) | The LLM proposes, code decides, humans approve risk, the log proves it. |

## Recording tools

- **Quickest:** macOS screen recording (`Cmd+Shift+5`) or OBS.
- **Repeatable:** [VHS](https://github.com/charmbracelet/vhs) renders a scripted terminal session to a GIF or MP4. Use `docs/demo.tape`: `brew install vhs`, then `vhs docs/demo.tape` from the repo root (it writes `docs/demo.mp4` and `docs/demo.gif`).
- **For READMEs:** `asciinema rec`, then convert with `agg`.

## Terminal tips

- Font size 18 pt or larger, dark theme, a window about 100 columns wide (the layout is built for 100).
- Clear the screen first (`clear`) and hide notifications.
- Keep the real `.env` out of frame; the demo never prints keys, but your editor might.
