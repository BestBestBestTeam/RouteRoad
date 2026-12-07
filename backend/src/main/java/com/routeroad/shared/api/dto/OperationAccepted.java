package com.routeroad.shared.api.dto;

import com.fasterxml.jackson.annotation.JsonProperty;
import java.util.UUID;

public record OperationAccepted(@JsonProperty("operation_id") UUID operationId, Clock clock) {}
