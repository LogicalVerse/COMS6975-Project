# Tested sample prompts

Each trip below ran end to end through `recover.app` against PostgreSQL: the requirements were read correctly, the team
booked a valid plan, the update was read correctly, and the plan after the update was valid. Results are from `experiments/app_eval.json`; agents are not deterministic,
so repeat runs can differ. Trips must use a route from `python -m recover.app routes`.

```bash
.venv/bin/python -m recover.app chat       # paste a trip at trip>, then its update at update>
```

Paste each trip as one line. Booked flights can vary between runs, so use a flight number from your own plan in the update.

**What works:** two or more named travelers; budgets with or without a fallback; deadlines with or without a fallback; "must fly with" vs "would like to".
**Updates that work:** a cancellation, a delay with a new arrival time, a fee or new price, a traveler's new deadline.
**What is refused:** routes with no flight table, flights not in the table, and updates of any other kind.

## San Francisco->Dallas

Trip prompt:

```text
Zoe and Leo are flying from San Francisco to Dallas.
Zoe: Absolute max for my ticket is $730. Would love to land by 13:00, although 16:00 is my real cutoff.
Leo: Ticket cap for me is $970, and any arrival that day is fine. Seat me on Zoe's flight if you can, otherwise whatever's cheapest for me.
```

Update: `Update from the airline desk: Airline update: flight F3817357 is delayed and will now arrive at 14:35.`

The controller chose `continue` and the final plan was valid.

## New Orleans->Miami

Trip prompt:

```text
Ravi and Priya are flying from New Orleans to Miami.
Ravi: $300 is all I've got for the flight, not a cent more. Touchdown after 20:00 is a dealbreaker.
Priya: I can pay up to $520. I don't care when we land that day. Same plane as Ravi would be nice but it's not essential.
```

Update: `Update from the airline desk: Airline update: flight F3660109 now carries a mandatory fee of $122 per passenger, so its total price is $310.`

The controller chose `revise_validate` and the final plan was valid.

## Denver->Seattle

Trip prompt:

```text
Ravi and Diego are flying from Denver to Seattle.
Ravi: Don't book me anything above $360. Try for 18:00. Anything up to 21:00 still works for me.
Diego: My limit is $710; timing doesn't matter to me. Seat me on Ravi's flight if you can, otherwise whatever's cheapest for me.
```

Update: `Update from the airline desk: Airline update: flight F3519512 is delayed and will now arrive at 19:55.`

The controller chose `continue` and the final plan was valid.

## Charlotte->Cleveland

Trip prompt:

```text
Noah and Nora are flying from Charlotte to Cleveland.
Noah: Absolute max for my ticket is $180. Would love to land by 20:30, although 23:30 is my real cutoff.
Nora: Ticket cap for me is $470, and any arrival that day is fine. Same plane as Noah would be nice but it's not essential.
```

Update: `Update from the airline desk: Airline update: flight F3631275 now carries a mandatory fee of $162 per passenger, so its total price is $275.`

The controller chose `revise_validate` and the final plan was valid.

## Dayton->Charlotte

Trip prompt:

```text
Elif and Diego are flying from Dayton to Charlotte.
Elif: $160 is all I've got for the flight, not a cent more. Touchdown after 09:00 is a dealbreaker.
Diego: I can pay up to $390. I don't care when we land that day.
```

Update: `Update from the airline desk: Airline update: flight F3796521 has been cancelled.`

The controller chose `continue` and the final plan was valid.

## Sarasota->Chicago

Trip prompt:

```text
Ava and Jonas are flying from Sarasota to Chicago.
Ava: Don't book me anything above $340. 17:00 arrival at the latest, my presentation depends on it.
Jonas: My limit is $700; timing doesn't matter to me.
```

Update: `Update from the airline desk: Airline update: flight F3984575 has been cancelled.`

The controller chose `continue` and the final plan was valid.

## Santa Ana->Houston

Trip prompt:

```text
Kai and Diego are flying from Santa Ana to Houston.
Kai: Absolute max for my ticket is $380. I've got to be on the ground in Houston no later than 16:00.
Diego: Ticket cap for me is $710, and any arrival that day is fine. Seat me on Kai's flight if you can, otherwise whatever's cheapest for me.
```

Update: `Update from the airline desk: Airline update: flight F3897369 is delayed and will now arrive at 20:28.`

The controller chose `continue` and the final plan was valid.

## Cincinnati->Atlanta

Trip prompt:

```text
Omar and Arjun are flying from Cincinnati to Atlanta.
Omar: $190 is all I've got for the flight, not a cent more. 12:00 would be great, but I'm fine up to 15:00.
Arjun: I can pay up to $460. I don't care when we land that day. Same plane as Omar would be nice but it's not essential.
```

Update: `Update from the airline desk: Airline update: flight F3520899 now carries a mandatory fee of $84 per passenger, so its total price is $245.`

The controller chose `revise_validate` and the final plan was valid.
