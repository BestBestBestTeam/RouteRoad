package com.routeroad.simulation.application.interfaces;

import java.time.LocalDate;
import java.util.Map;

public record ScenarioGenerationRequest(LocalDate date, int seed, Map<String, Object> config) {}
