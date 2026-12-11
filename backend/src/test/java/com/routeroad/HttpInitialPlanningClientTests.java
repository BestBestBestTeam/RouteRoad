package com.routeroad;

import com.routeroad.planning.application.interfaces.*;
import com.routeroad.planning.infrastructure.client.HttpInitialPlanningClient;
import com.routeroad.shared.application.exception.*;
import com.sun.net.httpserver.HttpServer;
import java.net.*;
import java.time.*;
import java.util.*;
import java.util.concurrent.*;
import org.junit.jupiter.api.*;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.ValueSource;
import tools.jackson.databind.json.JsonMapper;
import static org.assertj.core.api.Assertions.*;

/** TCP-проверки production адаптера; математический результат и writer Python здесь не имитируются. */
class HttpInitialPlanningClientTests {
    private static final JsonMapper JSON = JsonMapper.builder().build();
    private final UUID scenario = UUID.randomUUID(), token = UUID.randomUUID(), requestId = UUID.randomUUID();
    private HttpServer server;
    private ExecutorService executor;
    private HttpInitialPlanningClient client;
    private volatile int status;
    private volatile String body, received, generation, execution;
    private volatile long delay;

    @BeforeEach void start() throws Exception {
        status = 200;
        body = valid();
        server = HttpServer.create(new InetSocketAddress(InetAddress.getLoopbackAddress(), 0), 0);
        executor = Executors.newVirtualThreadPerTaskExecutor();
        server.setExecutor(executor);
        server.createContext("/assign", exchange -> {
            received = new String(exchange.getRequestBody().readAllBytes(), java.nio.charset.StandardCharsets.UTF_8);
            generation = exchange.getRequestHeaders().getFirst("X-Scenario-ID");
            execution = exchange.getRequestHeaders().getFirst("X-Execution-Token");
            try {
                if (delay > 0) Thread.sleep(delay);
                byte[] bytes = body.getBytes(java.nio.charset.StandardCharsets.UTF_8);
                exchange.getResponseHeaders().set("Content-Type", "application/json");
                exchange.sendResponseHeaders(status, bytes.length);
                exchange.getResponseBody().write(bytes);
            } catch (InterruptedException e) { Thread.currentThread().interrupt(); }
            finally { exchange.close(); }
        });
        server.start();
        client = make(Duration.ofSeconds(2));
    }

    private String valid() {
        return "{\"request_id\":\"" + requestId + "\",\"plan_version\":\"9007199254740993\",\"routes_written\":0,\"assignments_written\":0,\"unassigned\":[],\"metrics\":{\"total_distance_m\":0,\"violated_windows\":0,\"unassigned_count\":0,\"solve_time_ms\":1}}";
    }

    private HttpInitialPlanningClient make(Duration timeout) {
        return new HttpInitialPlanningClient(URI.create("http://localhost:" + server.getAddress().getPort()), Duration.ofSeconds(1), timeout, JSON);
    }

    private AssignRequest request(String algorithm) {
        return new AssignRequest(requestId, Instant.parse("2099-11-09T01:00:00Z"), algorithm,
                new AssignRequest.Scope(LocalDate.of(2099, 11, 9)), new AssignRequest.Config(30, "soft"));
    }

    @AfterEach void stop() {
        server.stop(0);
        executor.shutdownNow();
        client.close();
    }

    @ParameterizedTest @ValueSource(strings={"greedy", "ortools"})
    void sendsOnlyPlanningConfigAndPreservesBigint(String algorithm) {
        var result = client.assign(request(algorithm), scenario, token);
        assertThat(JSON.readTree(received)).isEqualTo(JSON.valueToTree(request(algorithm)));
        assertThat(JSON.readTree(received).get("config").size()).isEqualTo(2);
        assertThat(received).doesNotContain("n_orders", "n_couriers", "window_width");
        assertThat(generation).isEqualTo(scenario.toString());
        assertThat(execution).isEqualTo(token.toString());
        assertThat(result.version()).isEqualTo(9007199254740993L);
    }

    @ParameterizedTest @ValueSource(ints={429,500,503})
    void technicalHttpFailuresUseExistingBoundedRetry(int code) {
        status = code; body = "private traceback";
        assertThatThrownBy(() -> client.assign(request("greedy"), scenario, token)).isInstanceOf(RetryableCommandException.class);
    }

    @ParameterizedTest @ValueSource(ints={400,401,404,409})
    void businessAndUnavailableErrorsDoNotExposePython(int code) {
        status = code; body = "private traceback";
        assertThatThrownBy(() -> client.assign(request("greedy"), scenario, token))
                .isInstanceOfSatisfying(CommandException.class, e -> {
                    assertThat(e.code()).isEqualTo(code == 400 ? "VALIDATION_ERROR" : code == 409 ? "VERSION_CONFLICT" : "PLANNER_UNAVAILABLE");
                    assertThat(e.getMessage()).doesNotContain("traceback");
                });
    }

    @ParameterizedTest @ValueSource(strings={"malformed", "empty", "numeric_version", "missing_metrics", "null_count", "unknown_field"})
    void rejectsBrokenResponses(String fault) {
        body = switch(fault) {
            case "malformed" -> "broken private traceback";
            case "empty" -> "";
            case "numeric_version" -> valid().replace("\"9007199254740993\"", "9007199254740993");
            case "missing_metrics" -> valid().replace(",\"solve_time_ms\":1", "");
            case "null_count" -> valid().replace("\"routes_written\":0", "\"routes_written\":null");
            case "unknown_field" -> valid().replace("\"routes_written\":0", "\"routes_written\":0,\"unexpected\":true");
            default -> throw new AssertionError();
        };
        assertThatThrownBy(() -> client.assign(request("greedy"), scenario, token))
                .isInstanceOfSatisfying(CommandException.class, e -> assertThat(e.code()).isEqualTo("INVALID_PLAN"));
    }

    @Test void timeoutUsesTechnicalRetry() {
        delay = 250;
        try (var shortClient = make(Duration.ofMillis(30))) {
            assertThatThrownBy(() -> shortClient.assign(request("greedy"), scenario, token)).isInstanceOf(RetryableCommandException.class);
        }
    }

    @Test void connectionFailureUsesTechnicalRetry() throws Exception {
        try (var unused = new java.net.ServerSocket(0)) {
            int port = unused.getLocalPort();
            unused.close();
            try (var unavailable = new HttpInitialPlanningClient(URI.create("http://127.0.0.1:" + port), Duration.ofSeconds(1), Duration.ofSeconds(1), JSON)) {
                assertThatThrownBy(() -> unavailable.assign(request("greedy"), scenario, token)).isInstanceOf(RetryableCommandException.class);
            }
        }
    }
}
