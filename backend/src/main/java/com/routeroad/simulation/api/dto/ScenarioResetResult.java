package com.routeroad.simulation.api.dto;

import com.fasterxml.jackson.annotation.JsonProperty;
import java.util.UUID;

public record ScenarioResetResult(@JsonProperty("scenario_id") UUID scenarioId) {}
