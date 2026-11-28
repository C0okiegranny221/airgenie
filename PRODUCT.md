# Product

<!-- impeccable:product-schema 1 -->

## Platform

web

## Stack

Delegated: plain HTML/CSS/JS with no build step, served by the project's Python (FastAPI) server, which also runs the voice pipeline. One process, one origin, one tunnel link from the team's MacBook; nothing else to keep alive during judging (live until 3 Dec 2026). Chosen so a single `python server.py` brings up the whole demo.

## Users

Hackathon judges (Whispr hackathon) open a public link on their own laptop or phone, usually in a noisy venue or remotely, with a few minutes per project. Their job is to understand what AirGenie is, try a live call themselves, and score it. The main scoring criterion is voice quality and latency: how natural and how fast the spoken conversation feels.

## Product Purpose

AirGenie is a phone-style voice assistant for Indian air travellers. It answers questions about IndiGo baggage, change/cancellation/refund and flight-disruption policy, and DGCA passenger rights, from the public documents, in English, Hindi or Hinglish, and can look up fictional demo bookings by PNR and last name. After a call it writes a structured summary and can send it to WhatsApp. Success for this surface: a judge completes a real spoken exchange within a minute of arriving and comes away convinced the voice loop is fast and natural.

## Positioning

Spoken Hinglish in, spoken Hinglish out, grounded in the actual policy text: speech recognition, retrieval, embeddings and speech synthesis run locally, and every fee, weight and deadline comes from a policy table with a verbatim source quote or a retrieved passage. The disruption tools compute entitlements (meals, compensation, refunds) from a booking's facts instead of letting the model do arithmetic.

## Operating Context

- The backend runs on the team's MacBook (Apple Silicon) and is exposed through a tunnel; the LLM is Gemini 3.5 Flash-Lite (free tier, Flash as fallback) in the cloud, with occasional slow turns from free-tier load or network.
- Browser microphone access needs HTTPS (the tunnel provides it). Push-to-talk and typed input are both supported; typed input matters in noisy rooms.
- Local models handle one turn at a time; several judges at once will queue.
- Demo bookings: K7Q2PX / Mehta (on time), M4D8RT / Sharma (delayed 3 h 10 min), Z9F3LW / Qureshi (cancelled, under 24 h notice), T2H6NB / Iyer (infant, booked recently), P5V1CJ / Das (denied boarding). All fictional.

## Capabilities and Constraints

- Languages: English, Hindi, Hinglish (Hinglish replies are spoken by a Hindi voice from Devanagari text).
- Tools: baggage allowance and charges, change/cancellation rules, refund timelines, delay entitlements, denied-boarding and cancellation compensation, downgrade reimbursement, booking lookup.
- Call memory across turns; end-of-call structured summary with an automatic check that every figure quoted was actually said or returned by a tool.
- No barge-in on the laptop setup; bookings cannot be changed; fee amounts for changes and per-kg excess baggage are not in the collected documents.
- Not affiliated with IndiGo. The site must never use IndiGo's logo, colours, typography or anything that reads as an official IndiGo property; the name appears only to say whose public policies are used.

## Brand Commitments

- Name: AirGenie. No individual team credits on the public page.
- Must read as an independent demo, clearly labelled as such.

## Evidence on Hand

Measured on 16 Oct 2026 (report/LOG.md, report/08_voice, report/04_indexing_retrieval, report/09_eval):
- Speech recognition: mean word error rate 2.2% clean English, 3.4% Hinglish (synthetic speech, n=20 / 16); median STT time about 0.9 s per utterance.
- Speech synthesis: median 654 ms per sentence, real-time factor 0.11.
- Retrieval: top-4 hit 18/20 English and 10/12 Hinglish spot checks; median 34-128 ms.
- Answer eval (English, text): 30 correct, 2 partial, 0 wrong of 32 judged.
- Live calls: median about 3.5 s to first LLM text on turns with no tool calls, longer with booking lookups.
- Sources: DGCA CAR Sec 3 Series M Part IV; IndiGo Conditions of Carriage (domestic, international); passenger-rights notices; baggage policy; retrieved 16 Oct 2026.
- No testimonials, users or press exist; none may be invented.

## Product Principles

1. Get the judge talking to it fast: the live call is the product, everything else supports it.
2. Show the voice loop's speed honestly: real timings per turn, never invented numbers.
3. Grounded over fluent: every figure traceable to a source.
4. Bilingual by default: Hinglish is a first-class path, not a translation.
5. Honest demo: fictional data and non-affiliation stated plainly.

## Accessibility & Inclusion

Typed input as a full alternative to speaking; transcripts shown for every spoken reply; works on phone and laptop browsers.
