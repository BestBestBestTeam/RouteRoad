package com.routeroad.scenario.application.interfaces;

import com.routeroad.scenario.application.reader.ScenarioReader;
import java.util.Optional;

/** Постоянный барьер защищает и смену поколения, и подготовку самого первого сценария. */
public interface ScenarioMutationGuard {
    Optional<ScenarioReader.Scenario> lock();

    void requireHeld();
}
