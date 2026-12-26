# Agensi listing text

Copy these into the form at agensi.io/dashboard/submit. This file is not in the zip.

## Name

TripCraft: Budget Trip Planner

## Summary

Plans a full trip inside your budget, with live flight and hotel options, a weather-aware daily itinerary and a checked cost breakdown.

## What it does

- Finds live flight and hotel options for your dates, for one person or a family
- Compares nearby airports, counting the cost of getting there
- Builds a day-by-day itinerary around your interests and the weather
- Adds up every cost and keeps 10% of your budget as a buffer
- Switches to a cheaper hotel or trims daily costs when the plan goes over budget
- Shows you the full plan to approve or change

## Who it's for

| Who | What they get | A request to try |
|---|---|---|
| Budget travelers | A trip that fits a fixed amount | "Plan 4 days in Goa from Bengaluru for 40,000 rupees" |
| Families | One plan with costs for the whole group | "Plan a 5-day trip to Singapore for 2 adults and 2 kids" |
| Busy professionals | A weekend away without hours of searching | "Plan a weekend in Jaipur next month, I like food and history" |

## Description

Planning a trip means checking flights, hotels, weather and activities separately, then finding out it costs too much. TripCraft does it in one conversation and keeps the total inside your budget.

**How it works**

1. You give your cities, dates, budget and interests.
2. It looks up flights, hotels, the weather forecast and places to visit.
3. It writes a plan for each day, with indoor options when rain is expected.
4. A small script adds up the costs. If the total is too high, it picks a cheaper hotel, then trims daily costs.
5. You get the plan with a cost table, and approve it or ask for changes.

**Why this beats prompting it yourself**

Prices come from live searches, and a script does the sums the same way every time. If something can't be found, the plan says so.

**Use cases**

- Weekend trips and family holidays
- Checking whether a destination fits your budget
- Comparing flights and hotels for fixed dates

**Known limitations**

- It plans trips but doesn't book them.
- Prices can change until you book.
- Forecasts are only available for about the next two weeks.
- It plans one destination at a time, for up to 9 travelers per flight search.

## Compatibility note

Uses Python 3.8+ for the budget check. No packages or API keys needed.

## Agensi tools (5)

- `jinko:flights.search`
- `serpapi.google-flights`
- `jinko:hotels.search`
- `accuweather:get_weather`
- `agensi:google.serp.maps`

## Pricing

Free
