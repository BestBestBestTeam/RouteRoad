package com.routeroad.shared.application.exception;

/** Разрешает повтор той же сохранённой операции, не создавая нового бизнес-действия. */
public class RetryableCommandException extends RuntimeException {
    public RetryableCommandException() {
        super("Temporary command failure");
    }
}
