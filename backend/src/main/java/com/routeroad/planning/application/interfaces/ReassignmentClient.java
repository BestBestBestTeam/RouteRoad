package com.routeroad.planning.application.interfaces;

import com.fasterxml.jackson.annotation.JsonInclude;
import com.fasterxml.jackson.annotation.JsonProperty;
import com.routeroad.planning.domain.PlanningEventType;
import com.routeroad.planning.infrastructure.entity.PlanningMetrics;
import java.time.Instant;
import java.util.*;

public interface ReassignmentClient {
    @JsonInclude(JsonInclude.Include.NON_NULL)
    record Event(
            PlanningEventType type,
            @JsonProperty("courier_id") UUID courier,
            @JsonProperty("order_ids") List<UUID> orders,
            @JsonProperty("target_courier_id") UUID target,
            @JsonProperty("delay_s") Integer seconds) {}

    record Request(
            @JsonProperty("request_id") UUID requestId,
            Instant now,
            String algorithm,
            Event event) {}

    record Response(
            @JsonProperty("request_id") UUID requestId,
            @JsonProperty("plan_version")
                    @tools.jackson.databind.annotation.JsonDeserialize(
                            using = AssignResponse.DecimalVersion.class)
                    String planVersion,
            @JsonProperty("changed_couriers") List<UUID> changedCouriers,
            @JsonProperty("assignments_written") int assignmentsWritten,
            List<AssignResponse.Unassigned> unassigned,
            PlanningMetrics metrics) {}

    Response reassign(Request request, UUID scenario, UUID token);
}
