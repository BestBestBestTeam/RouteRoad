package com.routeroad.execution.api.dto;

import com.fasterxml.jackson.annotation.JsonProperty;
import com.routeroad.execution.api.MeetingController.Status;
import com.routeroad.orders.domain.ServiceOrderStatus;
import com.routeroad.planning.application.interfaces.AssignResponse.DecimalVersion;
import jakarta.validation.constraints.*;
import java.time.Instant;
import java.util.UUID;
import tools.jackson.databind.annotation.JsonDeserialize;

public record SyncAction(
        @NotNull @JsonProperty("client_action_id") UUID clientActionId,
        @NotNull @JsonProperty("order_id") UUID orderId,
        @NotNull ServiceOrderStatus status,
        @NotNull @JsonProperty("occurred_at") Instant occurredAt,
        @NotNull
                @JsonProperty("base_version")
                @JsonDeserialize(using = DecimalVersion.class)
                @Pattern(regexp = "[1-9][0-9]{0,18}")
                String baseVersion,
        @JsonProperty("previous_action_id") UUID previousActionId,
        @Size(max = 500) String reason) {
    public Status command() {
        return new Status(status, occurredAt, baseVersion, previousActionId, reason);
    }
}
