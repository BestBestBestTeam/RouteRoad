package com.routeroad;

import com.routeroad.shared.api.dto.Clock;
import com.routeroad.shared.application.*;
import com.routeroad.shared.application.interfaces.CommandStore;
import com.routeroad.shared.domain.*;
import com.routeroad.scenario.application.interfaces.ScenarioMutationGuard;
import org.junit.jupiter.api.*;
import org.junit.jupiter.api.condition.EnabledIfEnvironmentVariable;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.boot.test.web.server.LocalServerPort;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.test.annotation.DirtiesContext;
import org.springframework.test.context.*;
import org.springframework.transaction.PlatformTransactionManager;
import org.springframework.transaction.support.TransactionTemplate;
import tools.jackson.databind.json.JsonMapper;
import javax.sql.DataSource;
import java.net.*;
import java.net.http.*;
import java.time.*;
import java.util.*;
import static org.assertj.core.api.Assertions.*;

@SpringBootTest(
        webEnvironment = SpringBootTest.WebEnvironment.RANDOM_PORT,
        properties = {
            "routeroad.demo.enabled=true",
            "routeroad.demo.workday-start=08:00",
            "routeroad.commands.worker.enabled=false",
            "routeroad.generator.base-url=http://127.0.0.1:0",
            "routeroad.bootstrap.dispatcher.enabled=true",
                    "routeroad.bootstrap.dispatcher.login=unavailable-dispatcher",
            "routeroad.bootstrap.dispatcher.name=Dispatcher",
                    "routeroad.bootstrap.scenario.enabled=true",
            "routeroad.bootstrap.scenario.service-date=2099-11-09",
                    "routeroad.bootstrap.scenario.model-anchor-at=2099-11-09T01:00:00Z"
        })
@ActiveProfiles("local")
@EnabledIfEnvironmentVariable(named = "ROUTEROAD_REPOSITORY_TESTS", matches = "true")
@TestInstance(TestInstance.Lifecycle.PER_CLASS)
@DirtiesContext(classMode = DirtiesContext.ClassMode.AFTER_CLASS)
class GeneratorUnavailableLiveHttpPostgresTests {
    private static final String SCHEMA =
            "unavailable_http_" + UUID.randomUUID().toString().replace("-", "");
    private static final String PASSWORD = UUID.randomUUID().toString();

    @DynamicPropertySource
    static void isolated(DynamicPropertyRegistry props) {
        String url = System.getenv("DB_URL");
        props.add(
                "spring.datasource.url",
                () -> url + (url.contains("?") ? "&" : "?") + "currentSchema=" + SCHEMA);
        props.add("spring.flyway.default-schema", () -> SCHEMA);
        props.add("routeroad.bootstrap.dispatcher.password", () -> PASSWORD);
    }

    @LocalServerPort int port;
    @Autowired JsonMapper json;
    @Autowired JdbcTemplate jdbc;
    @Autowired DataSource dataSource;
    @Autowired CommandStore store;
    @Autowired CommandRequestHasher hasher;
    @Autowired CommandDocuments documents;
    @Autowired ScenarioMutationGuard guard;
    @Autowired PlatformTransactionManager transactions;

    String origin() {
        return "http://localhost:" + port;
    }

    HttpResponse<String> send(
            HttpClient client,
            String method,
            String path,
            String body,
            Map<String, String> headers,
            int expected)
            throws Exception {
        var b =
                HttpRequest.newBuilder(URI.create(origin() + path))
                        .timeout(Duration.ofSeconds(5))
                        .header("Origin", origin());
        if (body != null) {
            b.header("Content-Type", "application/json");
        }
        headers.forEach(b::header);
        var response =
                client.send(
                        b.method(
                                        method,
                                        body == null
                                                ? HttpRequest.BodyPublishers.noBody()
                                                : HttpRequest.BodyPublishers.ofString(body))
                                .build(),
                        HttpResponse.BodyHandlers.ofString());
        assertThat(response.statusCode()).as(path + " " + response.body()).isEqualTo(expected);
        assertThat(response.body()).doesNotContain(PASSWORD, "password_hash");
        System.out.printf("No Python live HTTP %s %s -> %d%n", method, path, response.statusCode());
        return response;
    }

    @Test
    void noRunningGeneratorDoesNotPreventQueueingOrReplayingArchivedOperation()
            throws Exception {
        try (var client =
                HttpClient.newBuilder()
                        .cookieHandler(new CookieManager(null, CookiePolicy.ACCEPT_ALL))
                        .build()) {
            send(client, "GET", "/api/health", null, Map.of(), 200);
            var initial = send(client, "GET", "/api/me", null, Map.of(), 401);
            var login =
                    send(
                            client,
                            "POST",
                            "/api/auth/login",
                            json.writeValueAsString(
                                    Map.of(
                                            "login",
                                            "unavailable-dispatcher",
                                            "password",
                                            PASSWORD)),
                            Map.of(
                                    "X-CSRF-Token",
                                    initial.headers().firstValue("X-CSRF-Token").orElseThrow()),
                            200);
            var user = json.readTree(login.body());
            String token = user.get("csrf_token").asString();
            UUID actor = UUID.fromString(user.get("id").asString());
            UUID current =
                    jdbc.queryForObject("select scenario_id from scenario_state", UUID.class);
            var queued =
                    send(
                            client,
                            "POST",
                            "/api/demo/scenarios",
                            "{\"date\":\"2099-11-09\"}",
                            Map.of(
                                    "X-CSRF-Token",
                                    token,
                                    "X-Scenario-ID",
                                    current.toString(),
                                    "Idempotency-Key",
                                    UUID.randomUUID().toString()),
                            202);
            var queuedOperation = json.readTree(queued.body()).get("operation_id").asString();
            var pending =
                    send(client, "GET", "/api/operations/" + queuedOperation, null, Map.of(), 200);
            assertThat(json.readTree(pending.body()).get("status").asString()).isEqualTo("pending");
            UUID old = UUID.randomUUID(), key = UUID.randomUUID(), operation = UUID.randomUUID();
            var parameters = new LinkedHashMap<String, Object>();
            parameters.put("date", LocalDate.of(2099, 11, 9));
            parameters.put("seed", null);
            var logical =
                    hasher.logical(new LogicalCommand("SCENARIO_LOAD", old, null, parameters));
            var clock = new Clock(old, Instant.parse("2099-11-09T01:00:00Z"), 0, 1L);
            new TransactionTemplate(transactions)
                    .executeWithoutResult(
                            s -> {
                                guard.lock();
                                store.save(
                                        new CommandRecord(
                                                operation,
                                                old,
                                                actor,
                                                key,
                                                "SCENARIO_LOAD",
                                                hasher.hash(logical),
                                                Map.of(
                                                        "logical",
                                                        logical,
                                                        "resolved",
                                                        Map.of(),
                                                        "execution",
                                                        Map.of(
                                                                "accepted_clock",
                                                                documents.object(clock),
                                                                "response_clock",
                                                                documents.object(clock))),
                                                ApiCommandStatus.SUCCEEDED,
                                                documents.tree(
                                                        Map.of(
                                                                "seed",
                                                                7,
                                                                "orders_count",
                                                                0,
                                                                "couriers_count",
                                                                0)),
                                                null,
                                                clock.now(),
                                                clock.now()));
                            });
            var accepted =
                    send(
                            client,
                            "POST",
                            "/api/demo/scenarios",
                            "{\"date\":\"2099-11-09\"}",
                            Map.of(
                                    "X-CSRF-Token",
                                    token,
                                    "X-Scenario-ID",
                                    old.toString(),
                                    "Idempotency-Key",
                                    key.toString()),
                            202);
            assertThat(json.readTree(accepted.body()).get("operation_id").asString())
                    .isEqualTo(operation.toString());
            var archived = send(client, "GET", "/api/operations/" + operation, null, Map.of(), 200);
            assertThat(json.readTree(archived.body()).get("clock").get("scenario_id").asString())
                    .isEqualTo(old.toString());
            send(
                    client,
                    "POST",
                    "/api/demo/scenarios",
                    "{\"date\":\"2099-11-09\",\"seed\":43}",
                    Map.of(
                            "X-CSRF-Token",
                            token,
                            "X-Scenario-ID",
                            old.toString(),
                            "Idempotency-Key",
                            key.toString()),
                    409);
            assertThat(jdbc.queryForObject("select count(*) from office", Integer.class)).isZero();
        }
    }

    @AfterAll
    void dropPrivateSchema() throws Exception {
        try (var c = dataSource.getConnection()) {
            c.setSchema("public");
            try (var s = c.createStatement()) {
                s.execute("drop schema " + SCHEMA + " cascade");
            }
        }
    }
}
