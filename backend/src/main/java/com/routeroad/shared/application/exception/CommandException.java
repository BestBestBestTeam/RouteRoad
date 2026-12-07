package com.routeroad.shared.application.exception;

/** Содержит только безопасную для API диагностику, без текста SQL и внешних исключений. */
public class CommandException extends RuntimeException {
    private final int status;
    private final String code;

    public CommandException(int status, String code, String message) {
        super(message);
        this.status = status;
        this.code = code;
    }

    public int status() {
        return status;
    }

    public String code() {
        return code;
    }
}
