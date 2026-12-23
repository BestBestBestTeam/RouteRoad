package com.routeroad;

import com.routeroad.shared.application.exception.*;
import com.routeroad.scenario.application.interfaces.*;
import com.routeroad.scenario.config.ScenarioGeneratorHttpConfiguration;
import com.routeroad.scenario.infrastructure.client.HttpScenarioGeneratorClient;
import com.sun.net.httpserver.HttpServer;
import org.junit.jupiter.api.*;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.ValueSource;
import org.springframework.boot.test.context.runner.ApplicationContextRunner;
import tools.jackson.databind.json.JsonMapper;
import java.net.*;
import java.nio.charset.StandardCharsets;
import java.time.*;
import java.util.*;
import java.util.concurrent.*;
import static org.assertj.core.api.Assertions.*;

/** Настоящий TCP-сервер проверяет транспорт без PostgreSQL и без Python. */
class HttpScenarioGeneratorClientTests {
    private final JsonMapper json = JsonMapper.builder().build();
    private final ScenarioGenerationRequest request =
            new ScenarioGenerationRequest(
                    LocalDate.of(2099, 11, 9),
                    -42,
                    ScenarioGeneratorConfig.effective(Map.of("n_orders", 2, "n_couriers", 1))
                            .asMap());
    private HttpServer server;
    private ExecutorService executor;
    private HttpScenarioGeneratorClient client;
    private volatile int status = 200;
    private volatile String response, contentType = "application/json";
    private volatile long delay, bodyDelay;
    private final BlockingQueue<String> received = new LinkedBlockingQueue<>();

    @BeforeEach
    void start() throws Exception {
        response = json.writeValueAsString(GeneratedScenarioFixture.generate(request));
        server = HttpServer.create(new InetSocketAddress(InetAddress.getLoopbackAddress(), 0), 0);
        executor = Executors.newVirtualThreadPerTaskExecutor();
        server.setExecutor(executor);
        server.createContext(
                "/generate-scenario",
                exchange -> {
                    received.add(
                            exchange.getRequestMethod()
                                    + " "
                                    + exchange.getRequestURI()
                                    + " "
                                    + exchange.getRequestHeaders().getFirst("Content-Type")
                                    + "\n"
                                    + new String(
                                            exchange.getRequestBody().readAllBytes(),
                                            StandardCharsets.UTF_8));
                    try {
                        if (delay > 0) {
                            Thread.sleep(delay);
                        }
                        byte[] bytes = response.getBytes(StandardCharsets.UTF_8);
                        exchange.getResponseHeaders().set("Content-Type", contentType);
                        exchange.sendResponseHeaders(status, bytes.length);
                        if (bodyDelay > 0) {
                            Thread.sleep(bodyDelay);
                        }
                        exchange.getResponseBody().write(bytes);
                    } catch (InterruptedException interrupted) {
                        Thread.currentThread().interrupt();
                    } finally {
                        exchange.close();
                    }
                });
        server.start();
        client = newClient(Duration.ofSeconds(2));
    }

    private URI url() {
        return URI.create("http://localhost:" + server.getAddress().getPort());
    }

    private HttpScenarioGeneratorClient newClient(Duration read) {
        return new HttpScenarioGeneratorClient(url(), Duration.ofSeconds(1), read, json);
    }

    @AfterEach
    void stop() {
        server.stop(0);
        executor.shutdownNow();
        client.close();
    }

    @Test
    void postsExactContractAndDecodesUuidTimestampsNullAndStringVersion() throws Exception {
        var result = client.generate(request);
        var wire = received.poll(2, TimeUnit.SECONDS).split("\n", 2);
        assertThat(wire[0]).isEqualTo("POST /generate-scenario application/json");
        assertThat(json.readTree(wire[1])).isEqualTo(json.valueToTree(request));
        assertThat(json.readTree(wire[1]).get("config").size()).isEqualTo(6);
        assertThat(json.readTree(wire[1]).get("config").get("point_source").asString()).isEqualTo("roads");
        assertThat(result.orders().getFirst().version()).isEqualTo(1);
        assertThat(result.couriers().getFirst().position()).isNull();
        assertThat(result.orders().getFirst().windowFrom())
                .isEqualTo(Instant.parse("2099-11-09T03:00:00Z"));
        assertThat(result.orders().getFirst().id())
                .isEqualTo(GeneratedScenarioFixture.id(-42, "order1"));
    }

    @Test
    void keepsReturnedConfigRatherThanReplacingItWithTheRequest() {
        var tree =
                (tools.jackson.databind.node.ObjectNode)
                        json.valueToTree(GeneratedScenarioFixture.generate(request));
        ((tools.jackson.databind.node.ObjectNode) tree.get("config")).put("speed_kmh", 31);
        response = tree.toString();
        assertThat(client.generate(request).config())
                .containsEntry("speed_kmh", 31)
                .doesNotContainKey("algorithm");
    }

    @ParameterizedTest
    @ValueSource(ints = {429, 500, 502, 503})
    void transientFailuresUseExistingDurableRetry(int code) {
        status = code;
        response = "private traceback and password";
        assertThatThrownBy(() -> client.generate(request))
                .isInstanceOf(RetryableCommandException.class)
                .hasMessage("Temporary command failure");
    }

    @Test
    void pythonValidationFailureDoesNotExposeItsBody() {
        status = 400;
        response = "private config and traceback";
        assertThatThrownBy(() -> client.generate(request))
                .isInstanceOfSatisfying(
                        CommandException.class,
                        e -> {
                            assertThat(e.code()).isEqualTo("VALIDATION_ERROR");
                            assertThat(e.getMessage()).doesNotContain("private");
                        });
    }

    @Test
    void unknownEndpointIsTerminalUnavailable() {
        status = 404;
        assertThatThrownBy(() -> client.generate(request))
                .isInstanceOfSatisfying(
                        CommandException.class,
                        e -> assertThat(e.code()).isEqualTo("GENERATOR_UNAVAILABLE"));
    }

    @ParameterizedTest
    @ValueSource(strings = {"", "null", "[]", "{broken}", "{}"})
    void invalidJsonIsSafeTerminalFailure(String body) {
        response = body;
        assertThatThrownBy(() -> client.generate(request))
                .isInstanceOfSatisfying(
                        CommandException.class,
                        e -> assertThat(e.code()).isEqualTo("INVALID_GENERATED_SCENARIO"));
    }

    @Test
    void invalidUuidTimestampAndMissingPositionCoordinateAreRejected() {
        for (String body :
                List.of(
                        response.replace(
                                GeneratedScenarioFixture.id(-42, "office").toString(), "bad-uuid"),
                        response.replace("2099-11-09T03:00:00Z", "not-a-date"),
                        response.replace(
                                "\"position\":null",
                                "\"position\":{\"lon\":82,\"at\":\"2099-11-09T03:00:00Z\"}"))) {
            response = body;
            assertThatThrownBy(() -> client.generate(request)).isInstanceOf(CommandException.class);
        }
    }

    @Test
    void readTimeoutIsRetryableAndBounded() {
        delay = 500;
        try (var shortClient = newClient(Duration.ofMillis(100))) {
            long started = System.nanoTime();
            assertThatThrownBy(() -> shortClient.generate(request))
                    .isInstanceOf(RetryableCommandException.class);
            assertThat(Duration.ofNanos(System.nanoTime() - started))
                    .isLessThan(Duration.ofSeconds(2));
        }
    }

    @Test
    void readTimeoutAfterHeadersIsAlsoRetryable() {
        bodyDelay = 500;
        try (var shortClient = newClient(Duration.ofMillis(100))) {
            assertThatThrownBy(() -> shortClient.generate(request))
                    .isInstanceOf(RetryableCommandException.class);
        }
    }

    @Test
    void wrongContentTypeAndUnknownFieldsAreRejected() {
        contentType = "text/plain";
        assertThatThrownBy(() -> client.generate(request)).isInstanceOf(CommandException.class);
        contentType = "application/json";
        response = response.replaceFirst("\\{", "{\"password_hash\":\"private\",");
        assertThatThrownBy(() -> client.generate(request)).isInstanceOf(CommandException.class);
    }

    @Test
    void connectionRefusedIsRetryable() {
        server.stop(0);
        assertThatThrownBy(() -> client.generate(request))
                .isInstanceOf(RetryableCommandException.class);
    }

    @Test
    void demoModeEnablesClientWithoutContactingGeneratorAtStartup() {
        var runner =
                new ApplicationContextRunner()
                        .withUserConfiguration(ScenarioGeneratorHttpConfiguration.class)
                        .withBean(JsonMapper.class, () -> json);
        runner.run(c -> assertThat(c).doesNotHaveBean(ScenarioGeneratorClient.class));
        var configured =
                runner.withPropertyValues(
                        "routeroad.generator.base-url=" + url(),
                        "routeroad.generator.connect-timeout=PT1S",
                        "routeroad.generator.read-timeout=PT2S");
        configured
                .withPropertyValues("routeroad.demo.enabled=false")
                .run(c -> assertThat(c).doesNotHaveBean(ScenarioGeneratorClient.class));
        configured
                .withPropertyValues("routeroad.demo.enabled=true")
                .run(c -> assertThat(c).hasSingleBean(ScenarioGeneratorClient.class));
        assertThat(received).isEmpty();
    }

    @Test
    void invalidTransportSettingsAreRejected() {
        assertThatThrownBy(
                        () ->
                                new HttpScenarioGeneratorClient(
                                        URI.create("file:///tmp/python"),
                                        Duration.ofSeconds(1),
                                        Duration.ofSeconds(1),
                                        json))
                .isInstanceOf(IllegalArgumentException.class);
        assertThatThrownBy(
                        () ->
                                new HttpScenarioGeneratorClient(
                                        url(), Duration.ZERO, Duration.ofSeconds(1), json))
                .isInstanceOf(IllegalArgumentException.class);
    }
}
