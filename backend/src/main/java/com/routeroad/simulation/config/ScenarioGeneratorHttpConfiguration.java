package com.routeroad.simulation.config;

import com.routeroad.simulation.infrastructure.client.HttpScenarioGeneratorClient;
import java.net.URI;
import java.time.Duration;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty;
import org.springframework.context.annotation.*;
import tools.jackson.databind.json.JsonMapper;

/** Выключенный адаптер не создаёт соединений и сохраняет прежний GENERATOR_UNAVAILABLE. */
@Configuration(proxyBeanMethods = false)
@Profile("!context-smoke")
@ConditionalOnProperty(name = "routeroad.generator.enabled", havingValue = "true")
public class ScenarioGeneratorHttpConfiguration {
    @Bean(destroyMethod = "close")
    HttpScenarioGeneratorClient scenarioGeneratorClient(
            @Value("${routeroad.generator.base-url}") URI baseUrl,
            @Value("${routeroad.generator.connect-timeout}") String connectTimeout,
            @Value("${routeroad.generator.read-timeout}") String readTimeout,
            JsonMapper json) {
        return new HttpScenarioGeneratorClient(
                baseUrl, Duration.parse(connectTimeout), Duration.parse(readTimeout), json);
    }
}
