"""
Tests for quarter filtering on orders (issue #3).
"""
import pytest


class TestQuarterFilter:
    """Quarters outside the data range must return nothing, not everything."""

    @pytest.mark.parametrize("quarter", ["Q1-2026", "Q2-2024"])
    def test_orders_quarter_without_data_is_empty(self, client, quarter):
        response = client.get(f"/api/orders?month={quarter}")
        assert response.status_code == 200
        assert response.json() == []

    def test_orders_quarter_with_data_filters_correctly(self, client):
        response = client.get("/api/orders?month=Q1-2025")
        assert response.status_code == 200
        data = response.json()
        assert len(data) > 0
        for order in data:
            assert order["order_date"][:7] in {"2025-01", "2025-02", "2025-03"}

    def test_dashboard_summary_quarter_without_data_has_no_orders(self, client):
        response = client.get("/api/dashboard/summary?month=Q1-2026")
        assert response.status_code == 200
        data = response.json()
        assert data["pending_orders"] == 0
        assert data["total_orders_value"] == 0
