package com.routeroad.shared.domain;

import java.time.Instant;
import java.util.Map;
import java.util.UUID;
import tools.jackson.databind.JsonNode;

/** Отсоединённый снимок позволяет очистить JPA-контекст при reset без потери состояния команды. */
public record CommandRecord(
        UUID id,
        UUID scenarioId,
        UUID actorId,
        UUID idempotencyKey,
        String type,
        String requestHash,
        Map<String, Object> request,
        ApiCommandStatus status,
        JsonNode result,
        JsonNode error,
        Instant createdAt,
        Instant updatedAt) {
    public CommandRecord change(
            Map<String, Object> request,
            ApiCommandStatus status,
            JsonNode result,
            JsonNode error,
            Instant at) {
        return new CommandRecord(
                id,
                scenarioId,
                actorId,
                idempotencyKey,
                type,
                requestHash,
                request,
                status,
                result,
                error,
                createdAt,
                at);
    }

    public boolean terminal() {
        return status == ApiCommandStatus.SUCCEEDED || status == ApiCommandStatus.FAILED;
    }
}
