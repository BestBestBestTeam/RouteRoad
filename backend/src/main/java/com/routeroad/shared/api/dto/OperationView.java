package com.routeroad.shared.api.dto;

import java.util.UUID;
import tools.jackson.databind.JsonNode;

public record OperationView(UUID id, String status, JsonNode result, JsonNode error, Clock clock) {}
