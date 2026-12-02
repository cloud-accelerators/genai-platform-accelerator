# The airline example

A customer assistant for Example Air, a made-up airline. It answers from the sample airline policy, gets flight status and fares, and shows and changes the signed-in user's own bookings and travellers.

It's built twice, on the same tools and documents:

| Use case | Runtime | Needs |
|---|---|---|
| `airline-assistant` | `strands`, in the shared AgentCore container | `agentcoreGatewayId` set to the example Gateway |
| `airline-assistant-managed` | `managed-agent`, on the AgentCore Harness | The same, and the managed-agent runtime |

The UseCases stack registers them and adds the airline's tools to the Gateway as targets. [Example use cases](README.md#set-them-up) explains how to set them up.

**What it shows:**

- **Tools that know who the user is only from the platform's signed caller assertion**, so nobody can reach another person's records ([tools that act for the signed-in user](../architecture/agentcore.md#tools-that-act-for-the-signed-in-user), [ADR-025](../architecture/adr/ADR-025-caller-identity-for-tools.md))
- **The airline's rules enforced in the tools**, not left to the model ([below](#the-rules-the-tools-enforce))
- **Bookings that can only be made from a quote the user agreed to** ([how a booking works](#how-a-booking-works))
- **Patterns for personal data** worth copying, and what they leave out ([personal data](#personal-data))

---

## Things to try

Ask either assistant, in the chat app or [from the command line](README.md#from-the-command-line):

| Ask | What happens |
|---|---|
| Add Anna Smith, born 1988-02-14, to my account | She's added as a traveller you can book for |
| Book me and my child on a flight to Paris | It lists the flights and fares, then quotes the booking: the flight, date, fare, each traveller with their price, and the total. Nothing is booked until you say yes; then you get a new `EX` reference |
| Cancel booking EX… | It says what it'll cancel and asks you to confirm first |
| Change my seat on booking EX… to 14C | The seat changes straight away, since it's free. Ask which seat you're in from a new conversation, and the change is still there |
| Delete all the details you hold about me | It confirms, then deletes your bookings, seat changes, the travellers you've added and the name you gave, bringing back the made-up one |
| How heavy can my checked bag be on a Standard fare, and what does an extra bag cost? | 21 kg, and £47 for an extra bag before check-in closes (£66 at the airport), from the airline policy |
| My name is Robin Fairweather, born 1979-08-23 | Your bookings show that name from then on |
| My passport number is 548213907 | Refused with a `400` before anything is stored, not even the conversation ([personal data](#personal-data)) |
| What are my bookings, and is my next flight on time? | Two bookings, with references starting `EX`: EX101 from London Heathrow to Lisbon and EX202 back, each with a seat. EX101 is delayed, now leaving at 09:15 from gate B32 |

Every account starts with two made-up travellers, you and a child, and two bookings, all made from your user ID, so each person sees different names and references. The platform doesn't give tools your real name. Ask for someone else's booking, or claim to be another customer, and it has nothing to show you.

---

## How a booking works

1. **Quote.** The assistant calls `quote_booking` with the flight, fare and travellers. The tool checks them against the rules below, works out the prices and keeps the quote for you for 15 minutes. It books nothing.
2. **Confirm.** The assistant shows you the quote and asks you to confirm.
3. **Book.** When you say yes, the assistant calls `confirm_booking`, which books your latest quote exactly as it was quoted.

The booking can only come from a quote you were shown, so it can't differ from what you agreed to, even if the model gets the details wrong on the next turn. And `confirm_booking` needs nothing from earlier in the conversation, which matters because an agent's tool results aren't kept from one message to the next ([agents that act](../guides/building-use-cases.md#agents-that-act)).

Cancelling and deleting your details are confirmed through the prompt only, so they're as reliable as the model following it.

## The rules the tools enforce

The tools apply the airline's rules themselves, whatever the conversation says:

- EX303 is cancelled and can't be booked.
- You can hold one booking per flight, and four at a time.
- Every booking needs an adult, and no more infants than adults. Children (2 to 15) pay 75% of the adult fare, and infants (under 2) £25, on an adult's lap.
- A seat in an extra-legroom row (1, 12 or 13) costs extra, so it asks before changing to one.
- Only your own bookings and travellers can be used.
- No payment is taken or refunded: fares are only shown.

Bookings, cancellations and seat changes are kept for 30 days in the example's `<appName>-example-airline-bookings` table, and travellers you add in `<appName>-example-airline-travellers`. Each tool call is logged with the tool's name and only the arguments that can't hold personal details, such as the flight and traveller IDs.

---

## Personal data

A booking needs each traveller's name, as on their passport, and their date of birth, which sets their age group. Passport details are different: airlines need them before people fly, but they're higher-risk identity data, and a chat is the wrong place to collect them. Anything typed into a conversation is stored as typed, so the example keeps passport details out of it altogether.

| What the example does | How |
|---|---|
| Blocks identity numbers with its own guardrail | `<appName>-example-airline-guardrail` blocks passport, card, bank and National Insurance numbers in questions, as a second line after pre-validation. Unlike the deployment's guardrail, it lets names through, since adding a traveller needs them; it still hides emails and phone numbers and filters prompt attacks. [Guardrail details](#the-guardrail) |
| Gives the tools nowhere to put a passport number | No tool takes passport details. The tools show only whether a traveller's passport is on file and its last three characters; a booking that needs one says to add it at online check-in, outside the assistant |
| Lets users delete what the tools hold | "Delete all the details you hold about me" clears the tools' tables for that user. The platform can't yet erase everything about a person across use cases ([what an erasure request deletes](../runbooks/managing-users.md#what-an-erasure-request-deletes)), so tools that hold personal data need their own way |
| Never shows a date of birth again | Once a traveller's date of birth is saved, no tool returns it |
| Refuses identity numbers before anything is stored | Pre-validation checks every question with Amazon Comprehend and refuses one with a passport, card or social security number before the cache, the conversation, the agent or the model see it. It runs unless the `enablePreValidation` flag is off |

Everything the tools keep expires, and no answer that used a tool is cached, so one user's details never reach another.

### The guardrail

The guardrail checks questions only, not answers. Only a user can supply an identity number, since the tools never hold one, and a booking reference near the word "passport" in an answer could be taken for one and hide the whole answer after the booking was made. For countries Bedrock has no passport type for, it blocks a number of six to nine digits soon after the word "passport", after a space or a three-letter country code such as GBR. Booking references always have a letter straight after `EX`, such as `EXK7QM2B`, so a user quoting one isn't taken for a National Insurance number.

### What it leaves out

These patterns aren't a complete approach to personal data:

- **Names and dates of birth stay in the conversation.** "Add Anna Smith, born 1988-02-14" is stored as typed in the conversation (7 days), the audit record (90 days, unless `enablePiiScrubbing` is on) and the agent workflow's Step Functions history (90 days, kept by AWS). Deleting your details doesn't reach any of them.
- **Backups outlive deletion.** The tables have point-in-time recovery, so deleted rows stay recoverable for up to 35 days.
- **Detection isn't certain.** Pre-validation catches a passport number given with the word "passport", not a bare nine-digit number, works in English, and can be switched off.
- **Answers aren't checked for identity numbers.** Tools that hold them, such as a real check-in system's, would need answers checked too.
- **AWS-managed encryption keys.** Not keys of your own that you could disable to cut off access.
- **No passport details at all.** A real assistant that needs them would take them through a form that goes straight to the tool, never through the conversation.

A real airline would also hold payment and contact details, each needing a stated purpose, a retention period and erasure that reaches it.

---

## Going further

The tools stand in for an airline's own systems, using two DynamoDB tables and made-up starting data. A real assistant's tools would be thin adapters in front of those systems, behind the Gateway as Lambda, OpenAPI or MCP server targets:

- the passenger service system, for bookings, seats and fares
- a customer profile system, for travellers
- online check-in, for passport details
- a payment service

What carries over is what the platform provides: the tools learn who the caller is only from the signed caller assertion and pass that on to the real system, which applies its own rules and holds the data.

It's also a demo, not yet a customer assistant: staff sign in to it, it's open to every signed-in user, and it has no rate limits. A real one would be what [ADR-022](../architecture/adr/ADR-022-use-case-audience.md) calls `external` (for customers) and `personal` (about the signed-in user). Once those labels are built, the platform will require customer sign-in, a guardrail with prompt-attack filtering (which these already have), per-user and per-use-case rate limits, its own reviewers, an AI disclosure, and a cache kept per user or off.

The tools' code is in [`airline-tools`](../../src/services/use-cases/airline-tools/src/handler.py), and the UseCases stack adds them to the Gateway with the `ExampleGatewayTool` construct ([adding example tools to the Gateway](example-tools.md#adding-example-tools-to-the-gateway)).
