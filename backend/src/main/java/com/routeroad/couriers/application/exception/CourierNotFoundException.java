package com.routeroad.couriers.application.exception;

public class CourierNotFoundException extends RuntimeException {
    public CourierNotFoundException() {
        super("Представитель не найден");
    }
}
