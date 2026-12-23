package com.routeroad.execution.domain;

/** Закрытый список причин из frontend-контракта; техническая ошибка не является причиной конфликта. */
public enum SyncConflictReason {
    ORDER_CANCELLED,
    ASSIGNMENT_CHANGED,
    ORDER_UNAVAILABLE,
    REFUSAL_ALREADY_ACCEPTED,
    OFFLINE_CHAIN_INVALID,
    DEPENDENCY_CONFLICT,
    VERSION_CONFLICT,
    INVALID_STATUS_TRANSITION,
    INVALID_OCCURRED_AT,
    WINDOW_CHANGED
}
