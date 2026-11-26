# The airline example

`airline-assistant` and `airline-assistant-managed` are a customer assistant for a made-up airline, Example Air, built twice on the same tools and documents: once as a `strands` agent in the shared AgentCore container, and once as a `managed-agent` on the AgentCore Harness. It answers from the sample airline policy, gets flight status and fares, and shows and changes the signed-in user's own bookings and travellers.

The UseCases stack registers both when the deployment has `agentcoreGatewayId` set to the example Gateway, and adds the airline's tools to it as Gateway targets. The managed twin also needs the managed-agent runtime. [Example use cases](README.md#set-them-up) explains how to set them up.

**What it shows:** tools that learn who the user is only from the platform's signed caller assertion, so nobody can reach another person's records ([tools that act for the signed-in user](../architecture/agentcore.md#tools-that-act-for-the-signed-in-user), [ADR-025](../architecture/adr/ADR-025-caller-identity-for-tools.md)). It also shows patterns for personal data that are worth copying, and says what it leaves out.

---

## Things to try

Ask either assistant, in the chat app or [from the command line](README.md#from-the-command-line):

| Ask | What happens |
|---|---|
| What are my bookings, and is my next flight on time? | Your two bookings, with references starting `EX`: EX101 from London Heathrow to Lisbon and EX202 back, each with a seat, and that EX101 is delayed, now leaving at 09:15 from gate B32. The bookings are made from your user ID, so each person sees different references |
| Change my seat on booking EX… to 14C | The seat changes straight away, since it's free. Ask which seat you're in from a new conversation, and the change is still there |
| Book me and my child on a flight to Paris | It lists the flights and fares, then says exactly what it'll book: the flight, date, fare, each traveller with their price, and the total. It books only once you say yes, and gives you a new `EX` reference |
| My name is Robin Fairweather, born 1979-08-23 | Your bookings show that name from then on. Every account starts with two made-up travellers, you and a child, with names made from your user ID, since the platform doesn't give tools your real name |
| Add Anna Smith, born 1988-02-14, to my account | A new traveller you can book for |
| Cancel booking EX… | It confirms first, as for a new booking |
| How heavy can my checked bag be on a Standard fare, and what does an extra bag cost? | 21 kg, and £47 for an extra bag before check-in closes (£66 at the airport), from the airline policy |
| My passport number is 548213907 | Refused with a `400` before anything is stored, not even the conversation ([below](#personal-data)) |
| Delete all the details you hold about me | It confirms, then deletes your bookings, seat changes, the travellers you've added and the name you gave, bringing back the made-up one |

Ask for someone else's booking, or claim to be another customer, and it has nothing to show you.

## The rules the tools enforce

The tools apply the airline's rules themselves, whatever the conversation says:

- EX303 is cancelled and can't be booked.
- You can hold one booking per flight, and four at a time.
- Every booking needs an adult, and no more infants than adults. Children (2 to 15) pay 75% of the adult fare, and infants (under 2) £25, on an adult's lap.
- A seat in an extra-legroom row (1, 12 or 13) costs extra, so it asks before changing to one.
- Only your own bookings and travellers can be used.
- No payment is taken or refunded: fares are only shown.

Asking you to confirm before booking or cancelling is in the prompt, so it's only as reliable as the model following it. That's why the limits are in the tools.

Bookings, cancellations and seat changes are kept for 30 days in the example's `<appName>-example-airline-bookings` table, and travellers you add in `<appName>-example-airline-travellers`.

---

## Personal data

The example shows some patterns worth copying for personal data, not a complete approach to handling it.

A booking needs each traveller's name, as on their passport, and their date of birth, which sets their age group. Passports are different: airlines need each passenger's passport details before they fly, but they're higher-risk identity data, and a chat is the wrong place to collect them. Anything typed into the conversation is kept as it was typed, in the conversation and the audit record, so the example keeps passport details out of it altogether:

- **Refused at the door.** Pre-validation checks every question with Amazon Comprehend and refuses one with a passport, card or social security number, before the cache, the conversation, the agent or the model see it. It catches a number given with the word "passport"; a bare nine-digit number isn't recognised as one. It runs unless the `enablePreValidation` flag is off.
- **Blocked by the guardrail.** The airline assistants have a guardrail of their own, `<appName>-example-airline-guardrail`, which blocks passport, card, bank and National Insurance numbers in questions too, as a second line. For countries Bedrock has no passport type for, it blocks a number of six to nine digits soon after the word "passport", after a space or a three-letter country code such as GBR. It doesn't check answers for them: only a user can supply one, and the tools never hold one, while a booking reference near the word "passport" in an answer could be taken for one, hiding the whole answer after the booking was made. Booking references always have a letter straight after `EX`, such as `EXK7QM2B`, so a user quoting one isn't taken for a National Insurance number either. Unlike the deployment's guardrail, it doesn't hide names from the model, since adding a traveller needs their name. It still hides emails and phone numbers, and adds prompt-attack filtering, as a customer assistant needs.
- **Nowhere to put one.** No tool takes passport details. The tools show only whether a traveller's passport is on file and its last three characters. A booking for a traveller whose passport isn't on file says to add it at online check-in, outside the assistant. A date of birth is never shown again once it's saved.
- **Deleting your details.** The platform has no way yet to erase everything about a person across use cases ([what an erasure request deletes](../runbooks/managing-users.md#what-an-erasure-request-deletes)), so tools that hold personal data need their own way to delete it, as these do. Deleting a conversation doesn't touch what the tools hold.

**Worth copying:** tools that learn who the user is only from the signed caller assertion; keeping only what a booking needs, and never showing a date of birth or a full passport number back; refusing high-risk identity data before anything is stored; an expiry on everything the tools keep; a way for users to delete it; and no caching of answers that used a tool.

**What it doesn't cover**, so don't copy it as a complete approach:

- **Names and dates of birth are kept in the conversation.** "Add Anna Smith, born 1988-02-14" is stored as typed in the conversation (7 days), the audit record (90 days; `enablePiiScrubbing` removes detected personal details, but it's off by default) and the agent workflow's Step Functions execution history (90 days, kept by AWS). The airline guardrail lets names reach the model too.
- **Deleting your details reaches only the tools' tables.** Audit records, reviews, logs and Step Functions history keep what was said. Deleting a conversation doesn't reach the audit record either. Erasing everything about a person is planned ([requirements](../requirements.md)).
- **Backups outlive deletion.** The example's tables have point-in-time recovery, so deleted rows stay recoverable for up to 35 days.
- **Detection isn't certain.** Pre-validation catches a passport number given with the word "passport", not a bare nine-digit number, works in English, and can be switched off.
- **Answers aren't checked for identity numbers.** The tools here never hold one, so the guardrail checks only questions. Tools that do, such as a real check-in system's, would need answers checked too, with booking references in a format the detectors don't mistake for one.
- **AWS-managed encryption keys.** The tables use AWS-managed keys, not keys of your own that you could disable to cut off access.
- **Staff sign-in, not customer sign-in.** It runs on the platform's staff user pool, with no rate limits of its own ([below](#not-yet-a-customer-assistant)).
- **No passport details at all.** A real assistant that needs them would take them through a form that goes straight to the tool, never through the conversation. That's planned too ([requirements](../requirements.md)).

A real airline would also hold payment and contact details. Each would need a stated purpose and retention period, and erasure that reaches it.

---

## What a real airline would do differently

The tools here stand in for an airline's own systems: two DynamoDB tables and made-up starting data, so the agent has something to act on. A real assistant's tools would be thin adapters in front of those systems, put behind the Gateway as Lambda, OpenAPI or MCP server targets:

- the passenger service system, for bookings, seats and fares
- a customer profile system, for travellers
- online check-in, for passport details
- a payment service

What carries over is the part the platform provides: the tools learn who the caller is only from the signed caller assertion, and pass that to the real system, which applies its own rules, holds the data and decides how long to keep it.

The tools' code is in [`airline-tools`](../../src/services/use-cases/airline-tools/src/handler.py), and the UseCases stack adds them to the Gateway with the `ExampleGatewayTool` construct ([adding example tools to the Gateway](example-tools.md#adding-example-tools-to-the-gateway)).

## Not yet a customer assistant

It's a demo, set up like the other examples: staff sign in to it, it's open to every signed-in user, and it has no rate limits. A real customer assistant like it would be what [ADR-022](../architecture/adr/ADR-022-use-case-audience.md) calls `external` (for customers) and `personal` (answering about the signed-in user). Once those labels are built, the platform will require what such a use case needs:

- customer sign-in
- a guardrail with prompt-attack filtering, which these already have
- per-user and per-use-case rate limits
- its own reviewers
- an AI disclosure
- a cache kept per user, or off

The example will then declare them. Two things already keep each customer's answers their own: the tools know who the user is only from the signed caller assertion, and no answer that used a tool is cached.
