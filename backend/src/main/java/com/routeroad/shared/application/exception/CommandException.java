package com.routeroad.shared.application.exception;

/** Содержит только безопасную для API диагностику, без текста SQL и внешних исключений. */
public class CommandException extends RuntimeException {
    private final java.util.Map<String, Object> details;

    public java.util.Map<String, Object> details() {
        return details;
    }

    private final int status;
    private final String code;

    public CommandException(int status, String code, String message) {
        this(status, code, message, java.util.Map.of());
    }

    public CommandException(
            int status, String code, String message, java.util.Map<String, Object> details) {
        super(message);
        this.details = details;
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
