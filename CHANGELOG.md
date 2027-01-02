# Changelog

## 0.13.1 — 2027-01-01
- The full check runs on 8 workers, about twice as fast on a busy PC.

## 0.13 — 2027-01-01
- Developer checks: GitHub Actions installs from `requirements.txt` alone and runs lint plus the full
  tests on every push; an optional pre-commit hook runs the same check locally.
- The test suite runs about 3x faster; `FOCUSAGENT_DEEP=1` keeps the full property-test counts.
- A test now fails if an imported package is missing from `requirements.txt`.

## 0.12 — 2026-12-30
- Group-chat texts no longer also show in each sender's private thread when the two copies differ
  only in spacing, are attachments, or the sender has duplicate contact cards.
- Safer linking of a notification to the number it came from: it needs matching words, and no one
  else with the same words nearby.
- Texts received during a Bluetooth outage keep their real order in History.
- Faster History with a large address book.

## 0.11 — 2026-12-29
- A group text whose notification and inbox copy arrive a few seconds apart shows once.

## 0.10 — 2026-12-28
- Sends finish as soon as the iPhone confirms them.

## 0.9 — 2026-12-28
- One long-lived message connection that recovers by itself; the iPhone's message alerts are read.

## 0.8 — 2026-12-28
- Replies to people who text from an email address.

## 0.7 — 2026-12-27
- Email addresses, typed numbers, safer group member matching.

## 0.6 — 2026-12-26
- Group chat replies through an iPhone Shortcut.

## 0.5 — 2026-12-25
- History, privacy views during a session, and corrections that teach the AI.

## 0.4 — 2026-12-24
- Focus sessions: rules plus Claude decide what may interrupt.

## 0.3 — 2026-12-24
- Replying and New message from the PC.

## 0.2 — 2026-12-23
- Background listener; texts with no notification filled in from the iPhone's inbox list.

## 0.1 — 2026-12-22
- Proof of concept: iPhone notifications read on Windows over Bluetooth LE.
