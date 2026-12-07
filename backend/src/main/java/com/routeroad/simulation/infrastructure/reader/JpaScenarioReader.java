package com.routeroad.simulation.infrastructure.reader;

import com.routeroad.simulation.application.reader.ScenarioReader;
import com.routeroad.simulation.infrastructure.repository.ScenarioStateRepository;
import java.util.Optional;
import org.springframework.stereotype.Component;

@Component
public class JpaScenarioReader implements ScenarioReader {
    private final ScenarioStateRepository scenarios;

    public JpaScenarioReader(ScenarioStateRepository scenarios) {
        this.scenarios = scenarios;
    }

    @Override
    public Optional<Scenario> findCurrent() {
        return scenarios.findAll().stream()
                .findFirst()
                .map(
                        state ->
                                new Scenario(
                                        state.getScenarioId(),
                                        state.getServiceDate(),
                                        state.getModelAnchorAt(),
                                        state.getRealAnchorAt(),
                                        state.getSpeed(),
                                        state.getRevision(),
                                        state.getConfig()));
    }
}
