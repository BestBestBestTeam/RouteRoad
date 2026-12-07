package com.routeroad.simulation.application.interfaces;

import java.time.*;
import java.util.*;

public interface ScenarioWriter {
    void clearSubjectData(UUID generation);

    void replaceEmpty(
            UUID oldGeneration,
            UUID newGeneration,
            LocalDate date,
            Instant modelAt,
            Instant realAt,
            long revision);

    boolean hasSubjectData();

    boolean hasAnySubjectData();

    boolean loaded(UUID generation);

    void load(
            UUID generation,
            GeneratedScenario scenario,
            Instant modelAt,
            Instant realAt,
            double speed,
            String initialAlgorithm);

    void createEmpty(UUID id, LocalDate date, Instant modelAt, Instant realAt, long revision);
}
