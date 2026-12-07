package com.routeroad.shared.domain;

import java.util.Map;
import java.util.UUID;

/** Не содержит выбранных сервером параметров и сведений конкретной попытки исполнения. */
public record LogicalCommand(
        int schemaVersion,
        String type,
        UUID scenarioId,
        UUID target,
        Map<String, Object> parameters) {
    public LogicalCommand(
            String type, UUID scenarioId, UUID target, Map<String, Object> parameters) {
        this(1, type, scenarioId, target, parameters);
    }
}
