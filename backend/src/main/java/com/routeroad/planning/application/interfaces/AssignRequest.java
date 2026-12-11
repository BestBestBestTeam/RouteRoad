package com.routeroad.planning.application.interfaces;

import com.fasterxml.jackson.annotation.JsonProperty;
import java.time.Instant;
import java.time.LocalDate;
import java.util.UUID;

/** Тело /assign сохраняет действующий контракт; generation/token передаются служебными заголовками. */
public record AssignRequest(
        @JsonProperty("request_id") UUID requestId,
        Instant now,
        String algorithm,
        Scope scope,
        Config config) {
    public record Scope(LocalDate date) {}

    public record Config(
            @JsonProperty("speed_kmh") double speedKmh,
            @JsonProperty("window_mode") String windowMode) {}
}
