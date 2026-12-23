package com.routeroad.execution.api.dto;

import com.fasterxml.jackson.annotation.JsonProperty;
import com.routeroad.execution.domain.SyncConflictReason;
import com.routeroad.orders.api.dto.OrderView;
import java.util.UUID;

public record SyncItemResult(
        @JsonProperty("client_action_id") UUID clientActionId,
        Result result,
        OrderView order,
        SyncConflictReason reason) {
    public enum Result {
        APPLIED,
        DUPLICATE,
        CONFLICT
    }
}
