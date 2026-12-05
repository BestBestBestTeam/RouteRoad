package com.routeroad.shared.api.dto;

import tools.jackson.databind.JsonNode;
import java.util.UUID;
public record OperationView(UUID id,String status,JsonNode result,JsonNode error,Clock clock) {}
