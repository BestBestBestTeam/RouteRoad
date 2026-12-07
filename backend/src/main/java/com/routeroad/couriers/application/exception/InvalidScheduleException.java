package com.routeroad.couriers.application.exception;

/** Подтверждённый маршрут противоречит текущим подтверждённым назначениям. Его частичные данные нельзя возвращать. */
public class InvalidScheduleException extends RuntimeException {
    public InvalidScheduleException() {
        super("Confirmed route and assignments are inconsistent");
    }
}
