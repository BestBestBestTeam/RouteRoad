package com.routeroad.planning.api;

import com.fasterxml.jackson.annotation.JsonFormat;
import com.fasterxml.jackson.annotation.JsonProperty;
import com.routeroad.planning.infrastructure.entity.PlanningMetrics;
import java.util.List;
import java.util.UUID;

public record PlanningResult(
        @JsonProperty("plan_version") @JsonFormat(shape = JsonFormat.Shape.STRING) Long planVersion,
        @JsonProperty("affected_courier_ids") List<UUID> affectedCourierIds,
        PlanningMetrics metrics) {}
