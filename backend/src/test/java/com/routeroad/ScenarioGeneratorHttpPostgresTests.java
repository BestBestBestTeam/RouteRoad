package com.routeroad;

import com.routeroad.shared.application.CommandDocuments;
import com.routeroad.shared.application.interfaces.CommandStore;
import com.routeroad.shared.application.service.BusinessCommandService;
import com.routeroad.shared.domain.ApiCommandStatus;
import com.routeroad.scenario.application.interfaces.*;
import com.routeroad.scenario.application.service.ScenarioBootstrapService;
import com.routeroad.scenario.config.DemoSettings;
import com.routeroad.scenario.infrastructure.repository.JpaScenarioWriter;
import com.routeroad.auth.application.service.AccountService;
import com.sun.net.httpserver.HttpServer;
import org.junit.jupiter.api.*;
import org.junit.jupiter.api.condition.EnabledIfEnvironmentVariable;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.ValueSource;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.boot.test.web.server.LocalServerPort;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.test.annotation.DirtiesContext;
import org.springframework.test.context.*;
import org.springframework.test.context.bean.override.mockito.MockitoSpyBean;
import org.springframework.test.util.AopTestUtils;
import tools.jackson.databind.JsonNode;
import tools.jackson.databind.json.JsonMapper;
import javax.sql.DataSource;
import java.net.*;
import java.net.http.*;
import java.nio.charset.StandardCharsets;
import java.time.*;
import java.util.*;
import java.util.concurrent.*;
import java.util.concurrent.atomic.AtomicInteger;
import java.util.function.Function;
import static org.assertj.core.api.Assertions.*;
import static org.mockito.Mockito.*;

/** Реальный Java HTTP → production RestClient → тестовый TCP-генератор → изолированная PostgreSQL. */
@SpringBootTest(
        webEnvironment = SpringBootTest.WebEnvironment.RANDOM_PORT,
        properties = {
            "routeroad.demo.enabled=true",
            "routeroad.demo.workday-start=08:00",
            "routeroad.commands.worker.enabled=false",
            "routeroad.demo.generator-config={\"n_orders\":2,\"n_couriers\":1}",
            "routeroad.generator.connect-timeout=PT1S",
            "routeroad.generator.read-timeout=PT5S"
        })
@ActiveProfiles("local")
@EnabledIfEnvironmentVariable(named = "ROUTEROAD_REPOSITORY_TESTS", matches = "true")
@TestInstance(TestInstance.Lifecycle.PER_CLASS)
@DirtiesContext(classMode = DirtiesContext.ClassMode.AFTER_CLASS)
class ScenarioGeneratorHttpPostgresTests {
    private static final String SCHEMA =
            "generator_http_" + UUID.randomUUID().toString().replace("-", "");
    private static final LocalDate DATE = LocalDate.of(2099, 11, 9);
    private static final Instant START = Instant.parse("2099-11-09T01:00:00Z");
    private static final JsonMapper JSON = JsonMapper.builder().build();
    private static final List<ScenarioGenerationRequest> REQUESTS = new CopyOnWriteArrayList<>();
    private static final AtomicInteger CALLS = new AtomicInteger();
    private static volatile Function<ScenarioGenerationRequest, Reply> behavior;
    private static HttpServer generator;
    private static ExecutorService generatorThreads;

    record Reply(int status, String body) {}

    @DynamicPropertySource
    static void isolated(DynamicPropertyRegistry props) throws Exception {
        String url = System.getenv("DB_URL");
        props.add(
                "spring.datasource.url",
                () -> url + (url.contains("?") ? "&" : "?") + "currentSchema=" + SCHEMA);
        props.add("spring.flyway.default-schema", () -> SCHEMA);
        generator =
                HttpServer.create(new InetSocketAddress(InetAddress.getLoopbackAddress(), 0), 0);
        generatorThreads = Executors.newVirtualThreadPerTaskExecutor();
        generator.setExecutor(generatorThreads);
        generator.createContext(
                "/generate-scenario",
                exchange -> {
                    try {
                        assertThat(exchange.getRequestMethod()).isEqualTo("POST");
                        assertThat(exchange.getRequestHeaders().getFirst("Content-Type"))
                                .isEqualTo("application/json");
                        var r =
                                JSON.readValue(
                                        exchange.getRequestBody(), ScenarioGenerationRequest.class);
                        REQUESTS.add(r);
                        CALLS.incrementAndGet();
                        var reply = behavior.apply(r);
                        byte[] bytes = reply.body().getBytes(StandardCharsets.UTF_8);
                        exchange.getResponseHeaders().set("Content-Type", "application/json");
                        exchange.sendResponseHeaders(reply.status(), bytes.length);
                        exchange.getResponseBody().write(bytes);
                    } finally {
                        exchange.close();
                    }
                });
        generator.start();
        props.add(
                "routeroad.generator.base-url",
                () -> "http://localhost:" + generator.getAddress().getPort());
    }

    private static Reply success(ScenarioGenerationRequest r) {
        return new Reply(200, JSON.writeValueAsString(GeneratedScenarioFixture.generate(r)));
    }

    @Autowired JdbcTemplate jdbc;
    @Autowired DataSource source;
    @Autowired BusinessCommandService commands;
    @Autowired CommandStore store;
    @Autowired CommandDocuments documents;
    @Autowired AccountService accounts;
    @Autowired ScenarioBootstrapService bootstrap;
    @MockitoSpyBean DemoSettings settings;
    @MockitoSpyBean JpaScenarioWriter writer;
    @LocalServerPort int port;
    private HttpClient browser;
    private String token;
    private UUID generation;
    private final String password = UUID.randomUUID().toString();

    private String origin() {
        return "http://localhost:" + port;
    }

    @BeforeEach
    void setup() throws Exception {
        clean();
        REQUESTS.clear();
        CALLS.set(0);
        behavior = ScenarioGeneratorHttpPostgresTests::success;
        accounts.initializeDispatcher("generator-dispatcher", password, "Диспетчер");
        generation = bootstrap.initialize(DATE, START);
        browser =
                HttpClient.newBuilder()
                        .cookieHandler(new CookieManager(null, CookiePolicy.ACCEPT_ALL))
                        .connectTimeout(Duration.ofSeconds(2))
                        .build();
        var initial = send("GET", "/api/me", null, Map.of(), 401);
        var login =
                send(
                        "POST",
                        "/api/auth/login",
                        JSON.writeValueAsString(
                                Map.of("login", "generator-dispatcher", "password", password)),
                        Map.of(
                                "X-CSRF-Token",
                                initial.headers().firstValue("X-CSRF-Token").orElseThrow()),
                        200);
        token = JSON.readTree(login.body()).get("csrf_token").asString();
    }

    @AfterEach
    void cleanup() {
        if (browser != null) {
            browser.close();
        }
        clean();
    }

    void clean() {
        assertThat(jdbc.queryForObject("select current_schema()", String.class)).isEqualTo(SCHEMA);
        for (String table :
                List.of(
                        "alert_order",
                        "alert",
                        "business_event",
                        "api_command",
                        "assignment",
                        "route_stop",
                        "route",
                        "planning_run",
                        "service_order",
                        "app_user",
                        "courier",
                        "office",
                        "scenario_state")) {
            jdbc.update("delete from " + table);
        }
    }

    @AfterAll
    void stop() throws Exception {
        generator.stop(0);
        generatorThreads.shutdownNow();
        try (var c = source.getConnection()) {
            c.setSchema("public");
            try (var s = c.createStatement()) {
                s.execute("drop schema " + SCHEMA + " cascade");
            }
        }
    }

    HttpResponse<String> send(
            String method, String path, String body, Map<String, String> headers, int expected)
            throws Exception {
        var b =
                HttpRequest.newBuilder(URI.create(origin() + path))
                        .timeout(Duration.ofSeconds(8))
                        .header("Origin", origin());
        headers.forEach(b::header);
        if (body != null) {
            b.header("Content-Type", "application/json");
        }
        var response =
                browser.send(
                        b.method(
                                        method,
                                        body == null
                                                ? HttpRequest.BodyPublishers.noBody()
                                                : HttpRequest.BodyPublishers.ofString(body))
                                .build(),
                        HttpResponse.BodyHandlers.ofString());
        assertThat(response.statusCode())
                .as(method + " " + path + " " + response.body())
                .isEqualTo(expected);
        assertThat(response.body())
                .doesNotContain(password, "private traceback", "request_hash", "lease_until");
        System.out.printf(
                "Generator integration HTTP %s %s -> %d%n", method, path, response.statusCode());
        return response;
    }

    UUID load(UUID key, UUID scenario, Integer seed, int expected) throws Exception {
        var body = new LinkedHashMap<String, Object>();
        body.put("date", DATE);
        if (seed != null) {
            body.put("seed", seed);
        }
        var response =
                send(
                        "POST",
                        "/api/demo/scenarios",
                        JSON.writeValueAsString(body),
                        Map.of(
                                "X-CSRF-Token",
                                token,
                                "X-Scenario-ID",
                                scenario.toString(),
                                "Idempotency-Key",
                                key.toString()),
                        expected);
        return expected == 202
                ? UUID.fromString(JSON.readTree(response.body()).get("operation_id").asString())
                : null;
    }

    UUID reset(UUID scenario) throws Exception {
        var r =
                send(
                        "POST",
                        "/api/demo/reset",
                        null,
                        Map.of(
                                "X-CSRF-Token",
                                token,
                                "X-Scenario-ID",
                                scenario.toString(),
                                "Idempotency-Key",
                                UUID.randomUUID().toString()),
                        202);
        UUID id = UUID.fromString(JSON.readTree(r.body()).get("operation_id").asString());
        commands.execute(commands.claim(Set.of("SCENARIO_RESET")).orElseThrow());
        return UUID.fromString(store.find(id).orElseThrow().result().get("scenario_id").asString());
    }

    void executeLoad() {
        commands.execute(commands.claim(Set.of("SCENARIO_LOAD")).orElseThrow());
    }

    void nextAttempt() throws Exception {
        long end = System.nanoTime() + TimeUnit.SECONDS.toNanos(4);
        while (System.nanoTime() < end) {
            var lease = commands.claim(Set.of("SCENARIO_LOAD"));
            if (lease.isPresent()) {
                commands.execute(lease.get());
                return;
            }
            Thread.sleep(25);
        }
        throw new AssertionError("Retry was not ready");
    }

    JsonNode operation(UUID id) throws Exception {
        return JSON.readTree(send("GET", "/api/operations/" + id, null, Map.of(), 200).body());
    }

    void assertEmptyFailure(UUID id, String code) throws Exception {
        var op = operation(id);
        assertThat(op.get("status").asString()).isEqualTo("failed");
        assertThat(op.get("error").get("code").asString()).isEqualTo(code);
        assertThat(op.get("result").isNull()).isTrue();
        for (String table : List.of("office", "courier", "service_order", "business_event")) {
            assertThat(jdbc.queryForObject("select count(*) from " + table, Long.class)).isZero();
        }
        assertThat(jdbc.queryForObject("select revision from scenario_state", Long.class))
                .isEqualTo(1);
        assertThat(jdbc.queryForObject("select seed from scenario_state", Integer.class)).isNull();
    }

    @ParameterizedTest
    @ValueSource(strings = {"greedy", "ortools"})
    void completeHttpPathAndIdempotencyUseOneSeedAndOneEffectiveConfig(String algorithm)
            throws Exception {
        var config = settings.generatorConfig();
        doReturn(algorithm).when(settings).initialAlgorithm();
        var scenarioConfig = new LinkedHashMap<>(config);
        scenarioConfig.put("algorithm", algorithm);
        UUID key = UUID.randomUUID();
        var id = load(key, generation, null, 202);
        assertThat(load(key, generation, null, 202)).isEqualTo(id);
        assertThat(operation(id).get("status").asString()).isEqualTo("pending");
        executeLoad();
        var op = operation(id);
        assertThat(op.get("status").asString()).isEqualTo("succeeded");
        assertThat(op.get("result").get("orders_count").asInt()).isEqualTo(2);
        assertThat(op.get("clock").get("revision").asString()).isEqualTo("2");
        assertThat(load(key, generation, null, 202)).isEqualTo(id);
        assertThat(CALLS.get()).isEqualTo(1);
        var sent = REQUESTS.getFirst();
        assertThat(sent.config()).isEqualTo(config).hasSize(6).doesNotContainKey("algorithm");
        var resolved = documents.section(store.find(id).orElseThrow().request(), "resolved");
        assertThat(resolved.get("config")).isEqualTo(config);
        assertThat(resolved.get("initial_algorithm")).isEqualTo(algorithm);
        assertThat(sent.date()).isEqualTo(DATE);
        assertThat(sent.seed()).isEqualTo(op.get("result").get("seed").asInt());
        assertThat(
                        JSON.readTree(
                                jdbc.queryForObject(
                                        "select config::text from scenario_state", String.class)))
                .isEqualTo(JSON.valueToTree(scenarioConfig));
        assertThat(jdbc.queryForList("select version from service_order", Long.class))
                .containsOnly(1L);
        assertThat(
                        jdbc.queryForObject(
                                "select count(*) from business_event where type='DATA_LOADED'",
                                Long.class))
                .isEqualTo(1);
        assertThat(
                        jdbc.queryForList(
                                "select number from service_order order by number", String.class))
                .containsExactly("RR-20991109-000001", "RR-20991109-000002");
        for (String path :
                List.of(
                        "/api/health",
                        "/api/workday",
                        "/api/orders",
                        "/api/couriers",
                        "/api/alerts",
                        "/api/history",
                        "/api/workday/map")) {
            send("GET", path, null, Map.of(), 200);
        }
        load(key, generation, 99, 409);
        load(UUID.randomUUID(), generation, 42, 409);
        System.out.println("Captured generator request: " + JSON.writeValueAsString(sent));
        System.out.println("Captured test-generator response: " + success(sent).body());
    }

    @Test
    void semanticNumericConfigIsValidatedAndStoredInCanonicalTypes() throws Exception {
        behavior =
                r -> {
                    var tree = JSON.valueToTree(GeneratedScenarioFixture.generate(r));
                    var config = (tools.jackson.databind.node.ObjectNode) tree.get("config");
                    config.put("speed_kmh", 30);
                    config.put("n_orders", 2.0);
                    return new Reply(200, tree.toString());
                };
        var id = load(UUID.randomUUID(), generation, 42, 202);
        executeLoad();
        assertThat(operation(id).get("status").asString()).isEqualTo("succeeded");
        var expected = new LinkedHashMap<>(settings.generatorConfig());
        expected.put("algorithm", settings.initialAlgorithm());
        assertThat(
                        JSON.readTree(
                                jdbc.queryForObject(
                                        "select config::text from scenario_state", String.class)))
                .isEqualTo(JSON.valueToTree(expected));
    }

    @ParameterizedTest
    @ValueSource(
            strings = {
                "unexpected_algorithm",
                "matching_algorithm",
                "null_algorithm",
                "missing_speed",
                "wrong_speed",
                "wrong_count",
                "duplicate_uuid",
                "wrong_version",
                "bad_coordinates",
                "malformed",
                "python_400"
            })
    void invalidResponsesCannotPartiallyLoad(String fault) throws Exception {
        behavior =
                r -> {
                    if (fault.equals("malformed")) {
                        return new Reply(200, "private traceback invalid json");
                    }
                    if (fault.equals("python_400")) {
                        return new Reply(400, "private traceback");
                    }
                    var s = GeneratedScenarioFixture.generate(r);
                    var tree = (tools.jackson.databind.node.ObjectNode) JSON.valueToTree(s);
                    switch (fault) {
                        case "unexpected_algorithm" ->
                                ((tools.jackson.databind.node.ObjectNode) tree.get("config"))
                                        .put("algorithm", "ortools");
                        case "matching_algorithm" ->
                                ((tools.jackson.databind.node.ObjectNode) tree.get("config"))
                                        .put("algorithm", "greedy");
                        case "null_algorithm" ->
                                ((tools.jackson.databind.node.ObjectNode) tree.get("config"))
                                        .putNull("algorithm");
                        case "missing_speed" ->
                                ((tools.jackson.databind.node.ObjectNode) tree.get("config"))
                                        .remove("speed_kmh");
                        case "wrong_speed" ->
                                ((tools.jackson.databind.node.ObjectNode) tree.get("config"))
                                        .put("speed_kmh", 31);
                        case "wrong_count" ->
                                ((tools.jackson.databind.node.ArrayNode) tree.get("orders"))
                                        .remove(0);
                        case "duplicate_uuid" ->
                                ((tools.jackson.databind.node.ObjectNode) tree.get("orders").get(1))
                                        .put("id", s.orders().getFirst().id().toString());
                        case "wrong_version" ->
                                ((tools.jackson.databind.node.ObjectNode) tree.get("orders").get(0))
                                        .put("version", "0");
                        case "bad_coordinates" ->
                                ((tools.jackson.databind.node.ObjectNode) tree.get("orders").get(0))
                                        .put("lat", 91);
                        default -> throw new AssertionError(fault);
                    }
                    return new Reply(200, tree.toString());
                };
        var id = load(UUID.randomUUID(), generation, 42, 202);
        executeLoad();
        assertEmptyFailure(
                id, fault.equals("python_400") ? "VALIDATION_ERROR" : "INVALID_GENERATED_SCENARIO");
    }

    @Test
    void previouslyAcceptedCommandKeepsItsOwnAlgorithmWithoutSendingItToGenerator()
            throws Exception {
        var id = load(UUID.randomUUID(), generation, 42, 202);
        var config = new LinkedHashMap<>(settings.generatorConfig());
        config.put("algorithm", "ortools");
        config.remove("point_source");
        // Воссоздаём старый формат записи с тем же содержанием команды и хешем идемпотентности.
        jdbc.update(
                "update api_command set request=jsonb_set(request,'{resolved,config}',cast(? as jsonb)) #- '{resolved,initial_algorithm}' where id=?",
                JSON.writeValueAsString(config),
                id);
        executeLoad();
        assertThat(operation(id).get("status").asString()).isEqualTo("succeeded");
        assertThat(REQUESTS.getFirst().config()).doesNotContainKey("algorithm")
                .hasSize(6).containsEntry("point_source", "roads");
        config.put("point_source", "roads");
        assertThat(
                        JSON.readTree(
                                jdbc.queryForObject(
                                        "select config::text from scenario_state", String.class)))
                .isEqualTo(JSON.valueToTree(config));
    }

    @Test
    void boundedRetriesPreserveParametersAndDoNotDuplicateImports() throws Exception {
        behavior = r -> CALLS.get() < 3 ? new Reply(503, "private traceback") : success(r);
        var id = load(UUID.randomUUID(), generation, null, 202);
        executeLoad();
        nextAttempt();
        nextAttempt();
        assertThat(operation(id).get("status").asString()).isEqualTo("succeeded");
        assertThat(REQUESTS).hasSize(3);
        assertThat(REQUESTS).allSatisfy(r -> assertThat(r).isEqualTo(REQUESTS.getFirst()));
        assertThat(jdbc.queryForObject("select count(*) from office", Long.class)).isEqualTo(1);
        assertThat(jdbc.queryForObject("select count(*) from api_command", Long.class))
                .isEqualTo(1);
        assertThat(jdbc.queryForObject("select count(*) from business_event", Long.class))
                .isEqualTo(1);
    }

    @Test
    void unavailableGeneratorEventuallyFailsAndDoesNotBreakReads() throws Exception {
        behavior = r -> new Reply(500, "private traceback");
        var id = load(UUID.randomUUID(), generation, 42, 202);
        executeLoad();
        nextAttempt();
        nextAttempt();
        assertEmptyFailure(id, "TEMPORARY_UNAVAILABLE");
        send("GET", "/api/health", null, Map.of(), 200);
        send("GET", "/api/workday", null, Map.of(), 200);
    }

    @Test
    void sqlFailureRollsBackObjectsClockAndEvent() throws Exception {
        doAnswer(
                        call -> {
                            call.callRealMethod();
                            throw new IllegalStateException("private insert failure");
                        })
                .when((JpaScenarioWriter) AopTestUtils.getUltimateTargetObject(writer))
                .load(any(), any(), any(), any(), anyDouble(), anyString());
        var id = load(UUID.randomUUID(), generation, 42, 202);
        executeLoad();
        assertEmptyFailure(id, "INTERNAL_ERROR");
    }

    @Test
    void invalidEffectiveConfigIsRejectedBeforeCommandAndHttp() throws Exception {
        doAnswer(
                        call -> {
                            throw new com.routeroad.shared.application.exception.CommandException(
                                    400,
                                    "VALIDATION_ERROR",
                                    "Некорректная конфигурация генератора");
                        })
                .when(settings)
                .generatorConfig();
        load(UUID.randomUUID(), generation, 42, 400);
        assertThat(CALLS.get()).isZero();
        assertThat(jdbc.queryForObject("select count(*) from api_command", Long.class)).isZero();
    }

    @Test
    void resetFencesDelayedHttpResultEvenWhenNewGenerationReusesUuids() throws Exception {
        var entered = new CountDownLatch(1);
        var release = new CountDownLatch(1);
        behavior =
                r -> {
                    entered.countDown();
                    await(release);
                    return success(r);
                };
        var id = load(UUID.randomUUID(), generation, 42, 202);
        var lease = commands.claim(Set.of("SCENARIO_LOAD")).orElseThrow();
        try (var pool = Executors.newVirtualThreadPerTaskExecutor()) {
            var future = pool.submit(() -> commands.execute(lease));
            try {
                assertThat(entered.await(3, TimeUnit.SECONDS)).isTrue();
                var old = generation;
                generation = reset(generation);
                assertThat(generation).isNotEqualTo(old);
                assertThat(operation(id).get("error").get("code").asString())
                        .isEqualTo("SCENARIO_RESET");
            } finally {
                release.countDown();
            }
            future.get(5, TimeUnit.SECONDS);
        }
        assertThat(jdbc.queryForObject("select count(*) from service_order", Long.class)).isZero();
        behavior = ScenarioGeneratorHttpPostgresTests::success;
        var fresh = load(UUID.randomUUID(), generation, 42, 202);
        executeLoad();
        assertThat(operation(fresh).get("status").asString()).isEqualTo("succeeded");
        assertThat(jdbc.queryForObject("select count(*) from service_order", Long.class))
                .isEqualTo(2);
        assertThat(REQUESTS.getFirst()).isEqualTo(REQUESTS.getLast());
    }

    @Test
    void expiredLeaseAndOldResponseCannotOverwriteNewExecution() throws Exception {
        var entered = new CountDownLatch(1);
        var release = new CountDownLatch(1);
        behavior =
                r -> {
                    if (CALLS.get() == 1) {
                        entered.countDown();
                        await(release);
                    }
                    return success(r);
                };
        var id = load(UUID.randomUUID(), generation, 42, 202);
        var old = commands.claim(Set.of("SCENARIO_LOAD")).orElseThrow();
        try (var pool = Executors.newVirtualThreadPerTaskExecutor()) {
            var future = pool.submit(() -> commands.execute(old));
            try {
                assertThat(entered.await(3, TimeUnit.SECONDS)).isTrue();
                jdbc.update(
                        "update api_command set request=jsonb_set(request,'{execution,lease_until}',to_jsonb('2000-01-01T00:00:00Z'::text)) where id=?",
                        id);
                var recovered = commands.claim(Set.of("SCENARIO_LOAD")).orElseThrow();
                assertThat(recovered.token()).isNotEqualTo(old.token());
                commands.execute(recovered);
                assertThat(store.find(id).orElseThrow().status())
                        .isEqualTo(ApiCommandStatus.SUCCEEDED);
            } finally {
                release.countDown();
            }
            future.get(5, TimeUnit.SECONDS);
        }
        assertThat(jdbc.queryForObject("select count(*) from service_order", Long.class))
                .isEqualTo(2);
        assertThat(
                        jdbc.queryForObject(
                                "select count(*) from business_event where type='DATA_LOADED'",
                                Long.class))
                .isEqualTo(1);
        assertThat(commands.apply(old, null)).isFalse();
        assertThat(REQUESTS).hasSize(2);
        assertThat(REQUESTS.getFirst()).isEqualTo(REQUESTS.getLast());
    }

    private static void await(CountDownLatch latch) {
        try {
            if (!latch.await(4, TimeUnit.SECONDS)) {
                throw new AssertionError("Generator release timeout");
            }
        } catch (InterruptedException e) {
            Thread.currentThread().interrupt();
            throw new IllegalStateException(e);
        }
    }
}
