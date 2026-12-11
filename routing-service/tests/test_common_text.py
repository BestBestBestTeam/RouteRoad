"""Тексты причин (app/core/common.py): время всегда показывается по +07:00."""
from __future__ import annotations

from datetime import timezone

from app.core.common import DISPLAY_TZ, infeasible_text
from tests.factories import BASE_LAT, BASE_LON, make_order, ts


def _order():
    return make_order("Иван", ts(9), ts(9, 30), 900, BASE_LAT, BASE_LON)


def test_texts_identical_for_utc_and_plus7() -> None:
    """Один и тот же момент в UTC и в +07:00 даёт побайтово один текст."""
    order = _order()
    order_utc = order.model_copy(update={
        "window_from": order.window_from.astimezone(timezone.utc),
        "window_to": order.window_to.astimezone(timezone.utc),
    })
    earliest = ts(10, 15)
    earliest_utc = earliest.astimezone(timezone.utc)

    assert infeasible_text(order_utc, earliest_utc) == infeasible_text(
        order, earliest)
    assert infeasible_text(order_utc, None) == infeasible_text(order, None)


def test_text_shows_local_time() -> None:
    """В тексте — локальное (+07) время окна и приезда, а не UTC-цифры."""
    order = _order()
    text = infeasible_text(order, ts(10, 15))
    assert "приедет к 10:15" in text
    assert "закрывается в 09:30" in text


def test_no_couriers_text_local_time() -> None:
    order = _order()
    text = infeasible_text(order, None)
    assert "не доедет до 09:30" in text


def test_display_tz_is_novosibirsk() -> None:
    assert ts(12).astimezone(DISPLAY_TZ).hour == 12
