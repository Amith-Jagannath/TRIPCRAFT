import os
import sys
import unittest

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "tripcraft", "scripts"))
from budget import plan

BASE = {
    "budget": 60000, "currency": "INR", "start_date": "2027-02-10", "end_date": "2027-02-13",
    "flights": [{"name": "B", "price_total": 16000}, {"name": "A", "price_total": 14000}],
    "hotels": [{"name": "Lux", "price_total": 27000, "rating": 9.5},
               {"name": "Mid", "price_total": 21000, "rating": 8.6},
               {"name": "Low", "price_total": 9000, "rating": 7.0}],
    "daily_costs": [2500, 3000, 3000, 1500],
}


class BudgetTest(unittest.TestCase):
    def run_plan(self, **changes):
        return plan({**BASE, **changes})

    def test_picks_cheapest_flight_and_best_affordable_hotel(self):
        r = self.run_plan()
        self.assertEqual((r["flight"]["name"], r["hotel"]["name"]), ("A", "Mid"))
        self.assertEqual(r["costs"]["total"], 14000 + 21000 + 10000 + 6000)
        self.assertEqual((r["status"], r["left"]), ("within_budget", 9000))

    def test_replans_to_cheaper_hotel(self):
        r = self.run_plan(daily_costs=[6000] * 4)
        self.assertEqual((r["hotel"]["name"], r["status"]), ("Low", "within_budget"))
        self.assertEqual(r["daily_cost_scale"], 1)

    def test_trims_daily_costs_to_exact_budget(self):
        r = self.run_plan(daily_costs=[10000] * 4)
        self.assertEqual((r["status"], r["costs"]["total"]), ("within_budget", 60000))
        self.assertAlmostEqual(r["daily_cost_scale"], 0.775)

    def test_reports_over_budget(self):
        r = self.run_plan(budget=20000)
        self.assertEqual((r["status"], r["over_by"]), ("over_budget", 10000))

    def test_live_result_over_budget(self):
        # Prices from the live Bengaluru-Goa test: every hotel was above the limit.
        r = self.run_plan(budget=30000, flights=[{"name": "IndiGo", "price_total": 7890.89}],
                          hotels=[{"name": "Heritage", "price_total": 41265.38, "rating": 9.2},
                                  {"name": "Holiday Inn", "price_total": 51476.45, "rating": 8.9}],
                          daily_costs=[1500, 2000, 2000, 1000])
        self.assertEqual((r["hotel"]["name"], r["status"], r["over_by"]), ("Heritage", "over_budget", 25406.27))

    def test_missing_and_day_trip(self):
        r = self.run_plan(flights=[], hotels=[])
        self.assertEqual((r["missing"], r["status"]), (["flights", "hotel"], "incomplete"))
        r = self.run_plan(end_date="2027-02-10", daily_costs=[100])
        self.assertEqual((r["hotel"], r["missing"]), (None, []))

    def test_road_trip_with_friends(self):
        r = self.run_plan(flights=[], hotels=[], not_needed=["flights", "hotel"],
                          other_costs=[{"name": "Fuel", "amount": 4000}])
        self.assertEqual((r["status"], r["missing"], r["costs"]["total"]), ("within_budget", [], 20000))

    def test_first_flight_wins_price_tie(self):
        r = self.run_plan(flights=[{"name": "Day", "price_total": 9000}, {"name": "Night", "price_total": 9000}])
        self.assertEqual(r["flight"]["name"], "Day")

    def test_live_goa_trip_fits(self):
        # Real prices from the live Bengaluru-Goa test, with sample daily costs.
        r = self.run_plan(budget=30000, start_date="2027-01-05", end_date="2027-01-08",
                          flights=[{"name": "6E 6168 / 6E 633", "price_total": 7868.01}],
                          hotels=[{"name": "Morjim Sunset Hotel", "price_total": 9793.71, "rating": 9.4},
                                  {"name": "Passions de Goa", "price_total": 11770.85, "rating": 8.6},
                                  {"name": "NAMAKA", "price_total": 10673.06, "rating": 8}],
                          daily_costs=[1000, 2500, 2500, 1000])
        self.assertEqual((r["hotel"]["name"], r["status"], r["left"]), ("Morjim Sunset Hotel", "within_budget", 2338.28))

    def test_live_singapore_family_over_budget(self):
        r = self.run_plan(budget=200000, start_date="2027-02-10", end_date="2027-02-14",
                          flights=[{"name": "6E 1247 / 6E 1458", "price_total": 102467.14}],
                          hotels=[{"name": "Holiday Inn Express Katong", "price_total": 91299.17, "rating": 8.4}],
                          daily_costs=[2000, 8000, 8000, 8000, 4000])
        self.assertEqual((r["status"], r["over_by"], r["daily_cost_scale"]), ("over_budget", 28766.31, 0.5))

    def test_currencies(self):
        for code in ("USD", "EUR", "JPY"):
            r = self.run_plan(currency=code, flights=[{"name": "A", "price_total": 100, "currency": code.lower()}])
            self.assertEqual((r["currency"], r["status"]), (code, "within_budget"))
        for key, item in (("flights", {"name": "A", "price_total": 100, "currency": "USD"}),
                          ("hotels", {"name": "H", "price_total": 100, "currency": "USD"}),
                          ("other_costs", {"name": "Visa", "amount": 30, "currency": "USD"})):
            with self.subTest(key), self.assertRaisesRegex(ValueError, "convert it first"):
                self.run_plan(**{key: [item]})

    def test_nearby_airport_counts_transfers(self):
        usual = {"name": "Usual", "price_total": 9000, "transfer_cost": 1000}
        r = self.run_plan(flights=[usual, {"name": "Nearby", "price_total": 7000, "transfer_cost": 4000}])
        self.assertEqual((r["flight"]["name"], r["costs"]["transfers"]), ("Usual", 1000))
        r = self.run_plan(flights=[usual, {"name": "Nearby", "price_total": 7000, "transfer_cost": 1500}])
        self.assertEqual(r["flight"]["name"], "Nearby")
        self.assertEqual(r["costs"]["total"], 7000 + 1500 + 21000 + 10000 + 6000)

    def test_live_miami_trip_in_usd(self):
        # Real prices from the live New York-Miami test; transfers and daily costs are samples.
        r = self.run_plan(budget=1200, currency="USD", start_date="2027-01-05", end_date="2027-01-08",
                          flights=[{"name": "Delta direct", "price_total": 391.55, "transfer_cost": 120, "currency": "USD"}],
                          hotels=[{"name": "Hotel Belleza", "price_total": 333.75, "rating": 8.8, "currency": "USD"},
                                  {"name": "Hotel Rendale", "price_total": 307.33, "rating": 8.5, "currency": "USD"},
                                  {"name": "Hotel Breakwater", "price_total": 421.94, "rating": 8.2, "currency": "USD"}],
                          daily_costs=[60, 110, 110, 60])
        self.assertEqual(r["status"], "within_budget")
        self.assertEqual((r["hotel"]["name"], r["costs"]["total"], str(r["left"])), ("Hotel Rendale", 1200, "0.0"))

    def test_live_rome_family_in_eur(self):
        # Real prices from the live Paris-Rome test; transfers and daily costs are samples.
        r = self.run_plan(budget=2500, currency="EUR", start_date="2027-02-10", end_date="2027-02-14",
                          flights=[{"name": "Transavia / Wizz", "price_total": 486.10, "transfer_cost": 150, "currency": "EUR"}],
                          hotels=[{"name": "c-hotels Club House", "price_total": 695.57, "rating": 8.8, "currency": "EUR"}],
                          daily_costs=[120, 200, 200, 200, 100])
        self.assertEqual((r["status"], r["costs"]["total"], r["daily_cost_scale"]), ("within_budget", 2401.67, 1.0))

    def test_rejects_bad_input(self):
        for bad in ({"budget": 0}, {"budget": "5"}, {"budget": float("nan")}, {"end_date": "2027-02-01"},
                    {"start_date": "x"}, {"daily_costs": [1]}, {"flights": [{"name": "A"}]},
                    {"not_needed": ["food"]}, {"other_costs": [{"name": "Visa"}]},
                    {"flights": [{"name": "A", "price_total": 1, "transfer_cost": -5}]}):
            with self.subTest(bad), self.assertRaises(ValueError):
                self.run_plan(**bad)


if __name__ == "__main__":
    unittest.main()
