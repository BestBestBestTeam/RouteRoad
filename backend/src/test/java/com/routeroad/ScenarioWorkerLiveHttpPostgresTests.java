package com.routeroad;

import com.routeroad.scenario.application.interfaces.*;
import com.routeroad.shared.infrastructure.worker.CommandWorker;
import org.junit.jupiter.api.*;
import org.junit.jupiter.api.condition.EnabledIfEnvironmentVariable;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.*;
import org.springframework.boot.test.web.server.LocalServerPort;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Primary;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.scheduling.annotation.ScheduledAnnotationBeanPostProcessor;
import org.springframework.test.annotation.DirtiesContext;
import org.springframework.test.context.*;
import tools.jackson.databind.JsonNode;
import tools.jackson.databind.json.JsonMapper;
import javax.sql.DataSource;
import java.net.*;
import java.net.http.*;
import java.time.*;
import java.util.*;
import java.util.concurrent.*;
import java.util.concurrent.atomic.AtomicInteger;
import static org.assertj.core.api.Assertions.*;

/** TCP, cookie-сессии и настоящий worker; генератор — единственная тестовая граница интеграции. */
@SpringBootTest(
        webEnvironment = SpringBootTest.WebEnvironment.RANDOM_PORT,
        properties = {
            "routeroad.demo.enabled=true",
            "routeroad.demo.workday-start=08:00",
            "routeroad.commands.worker.enabled=true",
            "routeroad.demo.generator-config={\"n_orders\":2,\"n_couriers\":1}",
            "routeroad.commands.poll-delay-ms=100",
            "routeroad.commands.lease-seconds=2",
            "routeroad.bootstrap.dispatcher.enabled=true",
            "routeroad.bootstrap.dispatcher.login=live-dispatcher",
            "routeroad.bootstrap.dispatcher.name=Live dispatcher",
            "routeroad.bootstrap.scenario.enabled=true",
            "routeroad.bootstrap.scenario.service-date=2099-11-09",
            "routeroad.bootstrap.scenario.model-anchor-at=2099-11-09T01:00:00Z"
        })
@ActiveProfiles("local")
@EnabledIfEnvironmentVariable(named = "ROUTEROAD_REPOSITORY_TESTS", matches = "true")
@TestInstance(TestInstance.Lifecycle.PER_CLASS)
@DirtiesContext(classMode = DirtiesContext.ClassMode.AFTER_CLASS)
class ScenarioWorkerLiveHttpPostgresTests {
    private static final String SCHEMA =
            "worker_http_" + UUID.randomUUID().toString().replace("-", "");
    private static final String PASSWORD = UUID.randomUUID().toString();

    @DynamicPropertySource
    static void isolated(DynamicPropertyRegistry props) {
        String url = System.getenv("DB_URL");
        props.add(
                "spring.datasource.url",
                () -> url + (url.contains("?") ? "&" : "?") + "currentSchema=" + SCHEMA);
        props.add("spring.flyway.default-schema", () -> SCHEMA);
        props.add("routeroad.bootstrap.dispatcher.password", () -> PASSWORD);
        props.add("routeroad.demo.representative-password", () -> PASSWORD);
    }

    @TestConfiguration(proxyBeanMethods = false)
    static class Configuration {
        @Bean
        @Primary
        BlockingGenerator generator() {
            return new BlockingGenerator();
        }
    }

    static class BlockingGenerator implements ScenarioGeneratorClient {
        final CountDownLatch entered = new CountDownLatch(1),
                release = new CountDownLatch(1),
                returned = new CountDownLatch(1);
        final AtomicInteger calls = new AtomicInteger();

        public GeneratedScenario generate(ScenarioGenerationRequest r) {
            if (calls.incrementAndGet() == 1) {
                entered.countDown();
                try {
                    if (!release.await(15, TimeUnit.SECONDS)) {
                        throw new IllegalStateException("Test release timeout");
                    }
                } catch (InterruptedException e) {
                    Thread.currentThread().interrupt();
                    throw new IllegalStateException(e);
                } finally {
                    returned.countDown();
                }
            }
            return GeneratedScenarioFixture.generate(r);
        }
    }

    @LocalServerPort int port;
    @Autowired JsonMapper json;
    @Autowired BlockingGenerator generator;
    @Autowired JdbcTemplate jdbc;
    @Autowired DataSource dataSource;
    @Autowired CommandWorker worker;
    @Autowired ScheduledAnnotationBeanPostProcessor scheduling;

    String origin() {
        return "http://localhost:" + port;
    }

    HttpClient client() {
        return HttpClient.newBuilder()
                .cookieHandler(new CookieManager(null, CookiePolicy.ACCEPT_ALL))
                .connectTimeout(Duration.ofSeconds(3))
                .build();
    }

    HttpResponse<String> send(
            HttpClient client,
            String method,
            String path,
            String body,
            Map<String, String> headers,
            int expected)
            throws Exception {
        var builder =
                HttpRequest.newBuilder(URI.create(origin() + path))
                        .timeout(Duration.ofSeconds(5))
                        .header("Origin", origin());
        if (body != null) {
            builder.header("Content-Type", "application/json");
        }
        headers.forEach(builder::header);
        builder.method(
                method,
                body == null
                        ? HttpRequest.BodyPublishers.noBody()
                        : HttpRequest.BodyPublishers.ofString(body));
        var response = client.send(builder.build(), HttpResponse.BodyHandlers.ofString());
        assertThat(response.statusCode())
                .as(method + " " + path + " " + response.body())
                .isEqualTo(expected);
        assertThat(response.body())
                .doesNotContain(PASSWORD, "password_hash", "execution", "lease_until");
        System.out.printf("Lifecycle live HTTP %s %s -> %d%n", method, path, response.statusCode());
        return response;
    }

    JsonNode get(HttpClient c, String path, int status) throws Exception {
        return json.readTree(send(c, "GET", path, null, Map.of(), status).body());
    }

    String login(HttpClient c, String login) throws Exception {
        var initial = send(c, "GET", "/api/me", null, Map.of(), 401);
        var response =
                send(
                        c,
                        "POST",
                        "/api/auth/login",
                        json.writeValueAsString(Map.of("login", login, "password", PASSWORD)),
                        Map.of(
                                "X-CSRF-Token",
                                initial.headers().firstValue("X-CSRF-Token").orElseThrow()),
                        200);
        return json.readTree(response.body()).get("csrf_token").asString();
    }

    UUID command(HttpClient c, String token, String path, String body, UUID generation, UUID key)
            throws Exception {
        return UUID.fromString(
                json.readTree(
                                send(
                                                c,
                                                "POST",
                                                path,
                                                body,
                                                Map.of(
                                                        "X-CSRF-Token",
                                                        token,
                                                        "X-Scenario-ID",
                                                        generation.toString(),
                                                        "Idempotency-Key",
                                                        key.toString()),
                                                202)
                                        .body())
                        .get("operation_id")
                        .asString());
    }

    JsonNode awaitOperation(HttpClient c, UUID id, String status) throws Exception {
        long deadline = System.nanoTime() + TimeUnit.SECONDS.toNanos(8);
        while (System.nanoTime() < deadline) {
            var value = get(c, "/api/operations/" + id, 200);
            if (value.get("status").asString().equals(status)) {
                return value;
            }
            Thread.sleep(50);
        }
        throw new AssertionError("Operation timeout: " + id);
    }

    @Test
    void heartbeatResetAndLostResponseWorkOverRealHttp() throws Exception {
        try (var dispatcher = client();
                var representative = client();
                var anonymous = client()) {
            assertThat(get(anonymous, "/api/health", 200).get("status").asString()).isEqualTo("UP");
            get(anonymous, "/api/operations/" + UUID.randomUUID(), 401);
            String token = login(dispatcher, "live-dispatcher");
            var initial = get(dispatcher, "/api/workday", 200);
            UUID a = UUID.fromString(initial.get("clock").get("scenario_id").asString());
            var loading =
                    command(
                            dispatcher,
                            token,
                            "/api/demo/scenarios",
                            "{\"date\":\"2099-11-09\",\"seed\":42}",
                            a,
                            UUID.randomUUID());
            assertThat(generator.entered.await(5, TimeUnit.SECONDS)).isTrue();
            var running = awaitOperation(dispatcher, loading, "running");
            String frozen = running.get("clock").get("now").asString();
            // Ждём дольше срока владения. Воркер должен продлить его при остановленных модельных часах.
            Thread.sleep(2300);
            assertThat(get(dispatcher, "/api/operations/" + loading, 200).get("status").asString())
                    .isEqualTo("running");
            assertThat(get(dispatcher, "/api/workday", 200).get("clock").get("now").asString())
                    .isEqualTo(frozen);
            var until =
                    jdbc.queryForObject(
                            "select request#>>'{execution,lease_until}' from api_command where id=?",
                            String.class,
                            loading);
            assertThat(Instant.parse(until)).isAfter(Instant.now());
            UUID key = UUID.randomUUID();
            var reset = command(dispatcher, token, "/api/demo/reset", null, a, key);
            var resetView = awaitOperation(dispatcher, reset, "succeeded");
            UUID b = UUID.fromString(resetView.get("result").get("scenario_id").asString());
            // Сброс успел завершиться, пока генератор ждал.
            assertThat(generator.release.getCount()).isEqualTo(1);
            var failed = awaitOperation(dispatcher, loading, "failed");
            assertThat(failed.get("error").get("code").asString()).isEqualTo("SCENARIO_RESET");
            assertThat(failed.get("clock").get("scenario_id").asString()).isEqualTo(a.toString());
            generator.release.countDown();
            assertThat(generator.returned.await(3, TimeUnit.SECONDS)).isTrue();
            var loaded =
                    command(
                            dispatcher,
                            token,
                            "/api/demo/scenarios",
                            "{\"date\":\"2099-11-09\",\"seed\":42}",
                            b,
                            UUID.randomUUID());
            var loadedView = awaitOperation(dispatcher, loaded, "succeeded");
            assertThat(loadedView.get("result").get("orders_count").asInt()).isEqualTo(2);
            System.out.println("Lifecycle live HTTP OperationView: " + loadedView);
            assertThat(get(dispatcher, "/api/orders", 200).get("total").asInt()).isEqualTo(2);
            assertThat(
                            get(dispatcher, "/api/couriers", 200)
                                    .get("items")
                                    .get(0)
                                    .get("login")
                                    .asString())
                    .isEqualTo("rep-01");
            String repToken = login(representative, "rep-01");
            get(
                    representative,
                    "/api/couriers/" + GeneratedScenarioFixture.id(42, "courier") + "/schedule",
                    200);
            get(representative, "/api/operations/" + loaded, 404);
            send(
                    representative,
                    "POST",
                    "/api/demo/reset",
                    null,
                    Map.of(
                            "X-CSRF-Token",
                            repToken,
                            "X-Scenario-ID",
                            b.toString(),
                            "Idempotency-Key",
                            UUID.randomUUID().toString()),
                    403);
            var resetAgain =
                    command(dispatcher, token, "/api/demo/reset", null, b, UUID.randomUUID());
            var finalReset = awaitOperation(dispatcher, resetAgain, "succeeded");
            UUID c = UUID.fromString(finalReset.get("result").get("scenario_id").asString());
            assertThat(command(dispatcher, token, "/api/demo/reset", null, a, key))
                    .isEqualTo(reset);
            assertThat(
                            get(dispatcher, "/api/operations/" + reset, 200)
                                    .get("clock")
                                    .get("scenario_id")
                                    .asString())
                    .isEqualTo(b.toString());
            assertThat(
                            get(dispatcher, "/api/operations/" + loaded, 200)
                                    .get("clock")
                                    .get("scenario_id")
                                    .asString())
                    .isEqualTo(b.toString());
            assertThat(
                            get(dispatcher, "/api/workday", 200)
                                    .get("clock")
                                    .get("scenario_id")
                                    .asString())
                    .isEqualTo(c.toString());
            assertThat(get(dispatcher, "/api/orders", 200).get("total").asInt()).isZero();
            get(representative, "/api/me", 401);
            send(dispatcher, "POST", "/api/auth/logout", null, Map.of("X-CSRF-Token", token), 204);
            get(dispatcher, "/api/workday", 401);
        } finally {
            generator.release.countDown();
        }
    }

    @AfterAll
    void dropPrivateSchema() throws Exception {
        generator.release.countDown();
        scheduling.destroy();
        worker.stop();
        try (var c = dataSource.getConnection()) {
            c.setSchema("public");
            try (var s = c.createStatement()) {
                s.execute("drop schema " + SCHEMA + " cascade");
            }
        }
    }
}
