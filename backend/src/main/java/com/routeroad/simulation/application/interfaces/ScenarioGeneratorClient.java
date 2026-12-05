package com.routeroad.simulation.application.interfaces;

/** Сетевой адаптер будет подключён отдельно. В обычной конфигурации фиктивной реализации нет. */
public interface ScenarioGeneratorClient {
    GeneratedScenario generate(ScenarioGenerationRequest request);
}
