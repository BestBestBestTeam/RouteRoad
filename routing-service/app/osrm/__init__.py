"""Время и расстояния по реальным дорогам: клиент OSRM и матрица-адаптер.

app/osrm ничего не знает про HTTP API и БД: наружу отдаёт только
TravelTimeMatrix (app/core/time_matrix.py) и OsrmUnavailable.
"""
