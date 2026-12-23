package com.routeroad;

import com.routeroad.shared.application.CommandDocuments;
import com.routeroad.shared.application.exception.CommandException;
import com.routeroad.scenario.application.interfaces.ScenarioGeneratorConfig;
import com.routeroad.scenario.config.DemoSettings;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.ValueSource;
import tools.jackson.databind.json.JsonMapper;
import java.util.Map;
import static org.assertj.core.api.Assertions.*;

class ScenarioGeneratorConfigTests {
    private final JsonMapper json = JsonMapper.builder().build();

    private DemoSettings settings(String config) {
        return new DemoSettings(
                true,
                "08:00",
                "Asia/Novosibirsk",
                0,
                config,
                10000,
                1000,
                json,
                new CommandDocuments(json));
    }

    @Test
    void defaultsResolveGenerationFieldsWithoutReducingImportLimits() {
        var settings = settings("{}");
        assertThat(settings.generatorConfig())
                .containsExactlyInAnyOrderEntriesOf(
                        Map.of(
                                "n_orders",
                                20,
                                "n_couriers",
                                5,
                                "window_width",
                                "medium",
                                "n_offices",
                                1,
                                "speed_kmh",
                                30.0,
                                "point_source",
                                "roads"));
        assertThat(settings("{\"point_source\":\"random\"}").generatorConfig())
                .containsEntry("point_source", "random");
        assertThat(settings.initialAlgorithm()).isEqualTo("greedy");
        assertThat(settings.maxOrders).isEqualTo(10000);
        assertThat(settings.maxCouriers).isEqualTo(1000);
    }

    @Test
    void typedNormalizationPreservesBothAlgorithmsAndSemanticNumbers() {
        var a =
                settings("{\"algorithm\":\"ortools\",\"n_orders\":2.0,\"speed_kmh\":30}")
                        .generatorConfig();
        var b =
                settings("{\"algorithm\":\"ortools\",\"n_orders\":2,\"speed_kmh\":30.0}")
                        .generatorConfig();
        assertThat(a).isEqualTo(b);
        assertThat(a).doesNotContainKey("algorithm");
        assertThat(settings("{\"algorithm\":\"ortools\"}").initialAlgorithm()).isEqualTo("ortools");
        assertThat(a.get("n_orders")).isInstanceOf(Integer.class);
        assertThat(a.get("speed_kmh")).isInstanceOf(Double.class);
        assertThat(
                        ScenarioGeneratorConfig.effective(
                                        Map.of("n_orders", 200, "n_couriers", 50, "speed_kmh", 120))
                                .orders())
                .isEqualTo(200);
    }

    @Test
    void generationConfigDoesNotAcceptPlanningMetadata() {
        assertThatThrownBy(() -> ScenarioGeneratorConfig.effective(Map.of("algorithm", "greedy")))
                .isInstanceOf(IllegalArgumentException.class);
    }

    @ParameterizedTest
    @ValueSource(
            strings = {
                "null",
                "[]",
                "not json",
                "{\"algorithm\":\"other\"}",
                "{\"n_orders\":0}",
                "{\"n_orders\":201}",
                "{\"n_orders\":2.5}",
                "{\"n_couriers\":0}",
                "{\"n_couriers\":51}",
                "{\"n_offices\":2}",
                "{\"window_width\":\"wide\"}",
                "{\"point_source\":\"other\"}",
                "{\"speed_kmh\":0}",
                "{\"speed_kmh\":121}",
                "{\"speed_kmh\":\"30\"}",
                "{\"n_orders\":null}",
                "{\"extra\":true}"
            })
    void invalidConfigurationHasSafeValidationError(String config) {
        assertThatThrownBy(() -> settings(config).generatorConfig())
                .isInstanceOfSatisfying(
                        CommandException.class,
                        e -> {
                            assertThat(e.status()).isEqualTo(400);
                            assertThat(e.code()).isEqualTo("VALIDATION_ERROR");
                            assertThat(e.getMessage())
                                    .isEqualTo("Некорректная конфигурация генератора");
                        });
    }
}
