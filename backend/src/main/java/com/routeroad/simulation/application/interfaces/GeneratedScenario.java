package com.routeroad.simulation.application.interfaces;

import com.fasterxml.jackson.annotation.*;
import com.routeroad.orders.domain.ServiceOrderStatus;
import com.routeroad.shared.api.dto.Position;
import java.time.*;
import java.util.*;

/** Внутренний контракт генератора; не содержит учётных записей, номеров заявок и результатов планирования. */
public record GeneratedScenario(
        LocalDate date,
        Integer seed,
        Map<String, Object> config,
        List<Office> offices,
        List<Courier> couriers,
        List<Order> orders) {
    public record Office(UUID id, String name, String address, Double lat, Double lon) {}

    public record Courier(
            UUID id,
            String name,
            @JsonProperty("office_id") UUID officeId,
            @JsonProperty("shift_start") Instant shiftStart,
            @JsonProperty("shift_end") Instant shiftEnd,
            Position position,
            @JsonProperty("is_available") Boolean available) {}

    public record Order(
            UUID id,
            @JsonProperty("client_name") String clientName,
            String address,
            String district,
            String product,
            Double lat,
            Double lon,
            @JsonProperty("window_from") Instant windowFrom,
            @JsonProperty("window_to") Instant windowTo,
            @JsonProperty("service_duration_s") Integer serviceDurationS,
            ServiceOrderStatus status,
            @JsonProperty("service_date") LocalDate serviceDate,
            @JsonFormat(shape = JsonFormat.Shape.STRING) Long version) {}
}
