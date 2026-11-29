package com.routeroad.shared.api.dto;

import tools.jackson.databind.JsonNode;

public record Change(String field, JsonNode before, JsonNode after) {}
