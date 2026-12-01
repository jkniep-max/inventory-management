"""
Tests for restocking recommendation and restocking order endpoints.
"""
from datetime import date, timedelta

import pytest

import main


@pytest.fixture(autouse=True)
def clear_restocking_orders():
    """Restocking orders are stored in a module-level list; isolate each test."""
    main.restocking_orders.clear()
    yield
    main.restocking_orders.clear()


def get_plan(client, budget):
    response = client.get(f"/api/restocking/recommendations?budget={budget}")
    assert response.status_code == 200
    return response.json()


class TestRestockingRecommendations:
    """Test suite for GET /api/restocking/recommendations."""

    def test_zero_budget_returns_no_items(self, client):
        plan = get_plan(client, 0)
        assert plan["items"] == []
        assert plan["total_cost"] == 0
        assert plan["full_cost"] > 0

    def test_large_budget_covers_every_target(self, client):
        plan = get_plan(client, 1_000_000)
        assert len(plan["items"]) > 0
        for item in plan["items"]:
            assert item["quantity"] == item["target_quantity"]
        assert plan["total_cost"] == pytest.approx(plan["full_cost"])
        assert plan["remaining"] == pytest.approx(1_000_000 - plan["full_cost"])

    def test_budget_is_never_exceeded(self, client):
        full_cost = get_plan(client, 0)["full_cost"]
        for budget in [1, 50, 999.99, full_cost / 3, full_cost / 2, full_cost - 1]:
            plan = get_plan(client, budget)
            assert plan["total_cost"] <= budget + 1e-6
            line_sum = sum(i["line_total"] for i in plan["items"])
            assert line_sum == pytest.approx(plan["total_cost"])

    def test_increasing_items_ranked_before_stable(self, client):
        plan = get_plan(client, 1_000_000)
        trends = [i["trend"].lower() for i in plan["items"]]
        first_stable = trends.index("stable")
        assert all(t == "increasing" for t in trends[:first_stable])
        assert all(t == "stable" for t in trends[first_stable:])

    def test_partial_budget_trims_top_item(self, client):
        plan = get_plan(client, 1000)
        top = plan["items"][0]
        assert top["trend"].lower() == "increasing"
        assert 0 < top["quantity"] <= top["target_quantity"]

    def test_decreasing_items_never_recommended(self, client):
        plan = get_plan(client, 1_000_000)
        assert all(i["trend"].lower() != "decreasing" for i in plan["items"])
        assert "MTR-304" not in {i["item_sku"] for i in plan["items"]}

    def test_line_totals_match_quantity_times_cost(self, client):
        plan = get_plan(client, 5000)
        for item in plan["items"]:
            assert item["line_total"] == pytest.approx(item["quantity"] * item["unit_cost"])
            assert item["lead_time_days"] > 0

    def test_negative_budget_rejected(self, client):
        response = client.get("/api/restocking/recommendations?budget=-1")
        assert response.status_code == 422

    def test_missing_budget_rejected(self, client):
        response = client.get("/api/restocking/recommendations")
        assert response.status_code == 422


class TestRestockingOrders:
    """Test suite for POST/GET /api/restocking-orders."""

    def place_recommended_order(self, client, budget=5000):
        plan = get_plan(client, budget)
        payload = {
            "budget": budget,
            "items": [{"item_sku": i["item_sku"], "quantity": i["quantity"]} for i in plan["items"]],
        }
        return plan, client.post("/api/restocking-orders", json=payload)

    def test_create_order(self, client):
        plan, response = self.place_recommended_order(client)
        assert response.status_code == 201

        order = response.json()
        assert order["order_number"] == "RST-0001"
        assert order["status"] == "Submitted"
        assert order["total_value"] == pytest.approx(plan["total_cost"])
        assert len(order["items"]) == len(plan["items"])

    def test_order_lead_time_is_slowest_item(self, client):
        plan, response = self.place_recommended_order(client)
        order = response.json()

        expected_lead = max(i["lead_time_days"] for i in plan["items"])
        assert order["lead_time_days"] == expected_lead

        submitted = date.fromisoformat(order["submitted_date"])
        assert submitted == date.today()
        assert date.fromisoformat(order["expected_delivery"]) == submitted + timedelta(days=expected_lead)

    def test_server_prices_items(self, client):
        """Totals come from the forecast data, not from anything the client sends."""
        forecasts = {f["item_sku"]: f for f in client.get("/api/demand").json()}
        response = client.post("/api/restocking-orders", json={
            "budget": 10_000,
            "items": [{"item_sku": "WDG-001", "quantity": 10, "unit_cost": 0.01}],
        })
        assert response.status_code == 201
        order = response.json()
        assert order["items"][0]["unit_cost"] == forecasts["WDG-001"]["unit_cost"]
        assert order["total_value"] == pytest.approx(10 * forecasts["WDG-001"]["unit_cost"])

    def test_orders_listed_newest_first(self, client):
        self.place_recommended_order(client, 1000)
        self.place_recommended_order(client, 2000)

        response = client.get("/api/restocking-orders")
        assert response.status_code == 200
        numbers = [o["order_number"] for o in response.json()]
        assert numbers == ["RST-0002", "RST-0001"]

    def test_list_empty_initially(self, client):
        response = client.get("/api/restocking-orders")
        assert response.status_code == 200
        assert response.json() == []

    def test_unknown_sku_rejected(self, client):
        response = client.post("/api/restocking-orders", json={
            "budget": 1000, "items": [{"item_sku": "NOPE-999", "quantity": 1}],
        })
        assert response.status_code == 400

    def test_over_budget_rejected(self, client):
        response = client.post("/api/restocking-orders", json={
            "budget": 10, "items": [{"item_sku": "CTL-330", "quantity": 5}],
        })
        assert response.status_code == 400
        assert main.restocking_orders == []

    def test_zero_quantity_rejected(self, client):
        response = client.post("/api/restocking-orders", json={
            "budget": 1000, "items": [{"item_sku": "WDG-001", "quantity": 0}],
        })
        assert response.status_code == 400

    def test_empty_items_rejected(self, client):
        response = client.post("/api/restocking-orders", json={"budget": 1000, "items": []})
        assert response.status_code == 422


class TestDemandForecastPricing:
    """The forecast endpoint now exposes pricing used by restocking."""

    def test_forecasts_include_cost_and_lead_time(self, client):
        data = client.get("/api/demand").json()
        assert len(data) > 0
        for forecast in data:
            assert forecast["unit_cost"] > 0
            assert forecast["lead_time_days"] > 0
