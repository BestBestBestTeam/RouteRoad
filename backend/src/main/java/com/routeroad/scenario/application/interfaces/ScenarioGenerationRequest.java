package com.routeroad.scenario.application.interfaces;

import java.time.LocalDate;
import java.util.Map;

public record ScenarioGenerationRequest(LocalDate date, int seed, Map<String, Object> config) {}
