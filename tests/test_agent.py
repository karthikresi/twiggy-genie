from app.agent.service import find_quantity


def test_find_quantity_ignores_price_and_eta_limits():
    assert find_quantity(
        "order something spicy under ₹300 that arrives in 30 minutes"
    ) is None


def test_find_quantity_reads_explicit_order_and_edit_quantities():
    assert find_quantity("order 10 paneer biryanis for the office") == 10
    assert find_quantity("chicken biryani for two") == 2
    assert find_quantity("make it three") == 3
