"""
Tests for restocking API endpoints (recommendations and restock orders).
"""
import pytest

import main


@pytest.fixture(autouse=True)
def reset_restock_orders():
    """Restock orders are stored in module memory; clear them so tests stay independent."""
    main.restock_orders.clear()
    yield
    main.restock_orders.clear()


class TestRestockRecommendationEndpoints:
    """Test suite for the budget-based restock recommendation endpoint."""

    def test_get_recommendations_structure(self, client):
        """Test the recommendation response has the expected fields."""
        response = client.get("/api/restock/recommendations?budget=5000")
        assert response.status_code == 200

        data = response.json()
        for field in ["budget", "total_cost", "remaining_budget", "full_restock_cost", "items"]:
            assert field in data
        assert len(data["items"]) > 0

        for item in data["items"]:
            for field in ["item_sku", "item_name", "trend", "demand_gap", "unit_cost",
                          "lead_time_days", "recommended_quantity", "line_total", "fully_funded"]:
                assert field in item
            assert isinstance(item["recommended_quantity"], int)
            assert 0 < item["recommended_quantity"] <= item["demand_gap"]

    def test_recommendations_stay_within_budget(self, client):
        """Test that recommended totals never exceed the budget at several levels."""
        for budget in [0, 10, 500, 2500, 7000, 100000]:
            data = client.get(f"/api/restock/recommendations?budget={budget}").json()
            assert data["total_cost"] <= budget + 0.01
            line_sum = sum(i["line_total"] for i in data["items"])
            assert abs(line_sum - data["total_cost"]) < 0.01
            assert abs(data["budget"] - data["total_cost"] - data["remaining_budget"]) < 0.01

    def test_recommendations_line_total_calculation(self, client):
        """Test that each line total equals quantity times unit cost."""
        data = client.get("/api/restock/recommendations?budget=5000").json()
        for item in data["items"]:
            assert abs(item["line_total"] - item["recommended_quantity"] * item["unit_cost"]) < 0.01

    def test_recommendations_zero_budget(self, client):
        """Test that a zero budget yields no recommendations."""
        data = client.get("/api/restock/recommendations?budget=0").json()
        assert data["items"] == []
        assert data["total_cost"] == 0

    def test_recommendations_full_budget_funds_everything(self, client):
        """Test that budget equal to full restock cost funds every item fully."""
        full_cost = client.get("/api/restock/recommendations?budget=0").json()["full_restock_cost"]
        data = client.get(f"/api/restock/recommendations?budget={full_cost}").json()
        assert all(item["fully_funded"] for item in data["items"])
        assert abs(data["total_cost"] - full_cost) < 0.01

    def test_recommendations_exclude_non_positive_gaps(self, client):
        """Test that items with flat or falling demand are not recommended."""
        forecasts = client.get("/api/demand").json()
        no_gap = {f["item_sku"] for f in forecasts if f["forecasted_demand"] <= f["current_demand"]}
        data = client.get("/api/restock/recommendations?budget=100000").json()
        assert not no_gap & {i["item_sku"] for i in data["items"]}

    def test_recommendations_prioritize_increasing_trend(self, client):
        """Test that increasing-demand items come before others."""
        data = client.get("/api/restock/recommendations?budget=100000").json()
        trends = [i["trend"].lower() for i in data["items"]]
        assert trends[0] == "increasing"
        first_non_increasing = next((n for n, t in enumerate(trends) if t != "increasing"), len(trends))
        assert all(t != "increasing" for t in trends[first_non_increasing:])

    def test_recommendations_negative_budget(self, client):
        """Test that a negative budget is rejected."""
        response = client.get("/api/restock/recommendations?budget=-1")
        assert response.status_code == 400

    def test_recommendations_missing_budget(self, client):
        """Test that budget is a required query parameter."""
        response = client.get("/api/restock/recommendations")
        assert response.status_code == 422


class TestRestockOrderEndpoints:
    """Test suite for submitting and listing restock orders."""

    def _recommended_lines(self, client, budget):
        data = client.get(f"/api/restock/recommendations?budget={budget}").json()
        return [{"item_sku": i["item_sku"], "quantity": i["recommended_quantity"]} for i in data["items"]]

    def test_get_restock_orders_initially_empty(self, client):
        """Test that no restock orders exist before any are submitted."""
        response = client.get("/api/restock-orders")
        assert response.status_code == 200
        assert response.json() == []

    def test_create_restock_order(self, client):
        """Test submitting a restock order built from recommendations."""
        lines = self._recommended_lines(client, 3000)
        response = client.post("/api/restock-orders", json={"budget": 3000, "items": lines})
        assert response.status_code == 201

        order = response.json()
        assert order["order_number"] == "RST-0001"
        assert order["status"] == "Submitted"
        assert order["total_cost"] <= 3000
        assert len(order["items"]) == len(lines)
        assert "T" in order["order_date"]
        assert "T" in order["expected_delivery"]

    def test_restock_order_lead_time_calculation(self, client):
        """Test that order lead time is the longest item lead time."""
        lines = self._recommended_lines(client, 100000)
        order = client.post("/api/restock-orders", json={"budget": 100000, "items": lines}).json()
        assert order["lead_time_days"] == max(i["lead_time_days"] for i in order["items"])

    def test_restock_order_uses_server_prices(self, client):
        """Test that line totals use forecast unit costs, not client input."""
        forecasts = {f["item_sku"]: f for f in client.get("/api/demand").json()}
        order = client.post("/api/restock-orders", json={
            "budget": 10000, "items": [{"item_sku": "WDG-001", "quantity": 10}]
        }).json()
        expected = 10 * forecasts["WDG-001"]["unit_cost"]
        assert abs(order["total_cost"] - expected) < 0.01

    def test_submitted_order_listed_newest_first(self, client):
        """Test that submitted orders are returned newest first."""
        for qty in (1, 2):
            client.post("/api/restock-orders", json={
                "budget": 1000, "items": [{"item_sku": "FLT-405", "quantity": qty}]
            })
        orders = client.get("/api/restock-orders").json()
        assert [o["order_number"] for o in orders] == ["RST-0002", "RST-0001"]

    def test_create_restock_order_over_budget(self, client):
        """Test that an order exceeding the budget is rejected."""
        response = client.post("/api/restock-orders", json={
            "budget": 10, "items": [{"item_sku": "WDG-001", "quantity": 100}]
        })
        assert response.status_code == 400
        assert "budget" in response.json()["detail"].lower()

    def test_create_restock_order_unknown_sku(self, client):
        """Test that an unknown SKU is rejected."""
        response = client.post("/api/restock-orders", json={
            "budget": 1000, "items": [{"item_sku": "NOPE-999", "quantity": 1}]
        })
        assert response.status_code == 400

    def test_create_restock_order_duplicate_sku(self, client):
        """Test that a SKU listed twice is rejected."""
        response = client.post("/api/restock-orders", json={
            "budget": 1000,
            "items": [{"item_sku": "FLT-405", "quantity": 1}, {"item_sku": "FLT-405", "quantity": 1}]
        })
        assert response.status_code == 400

    def test_create_restock_order_invalid_payloads(self, client):
        """Test that empty items and non-positive quantities fail validation."""
        assert client.post("/api/restock-orders", json={"budget": 1000, "items": []}).status_code == 422
        assert client.post("/api/restock-orders", json={
            "budget": 1000, "items": [{"item_sku": "FLT-405", "quantity": 0}]
        }).status_code == 422
