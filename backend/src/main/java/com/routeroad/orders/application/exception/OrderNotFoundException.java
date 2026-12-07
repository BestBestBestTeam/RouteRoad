package com.routeroad.orders.application.exception;

public class OrderNotFoundException extends RuntimeException {
    public OrderNotFoundException() {
        super("Заявка не найдена");
    }
}
