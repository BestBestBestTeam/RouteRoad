package com.routeroad.scenario.config;

import com.routeroad.scenario.infrastructure.client.HttpScenarioGeneratorClient;
import java.net.URI;
import java.time.Duration;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty;
import org.springframework.context.annotation.*;
import tools.jackson.databind.json.JsonMapper;

/** Клиент учебного режима обращается к Python при загрузке сценария. */
@Configuration(proxyBeanMethods = false)
@Profile("!context-smoke")
@ConditionalOnProperty(name = "routeroad.demo.enabled", havingValue = "true")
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
