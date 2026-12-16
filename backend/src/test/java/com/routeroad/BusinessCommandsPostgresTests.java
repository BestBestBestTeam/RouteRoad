package com.routeroad;

import com.routeroad.shared.application.*;
import com.routeroad.shared.application.exception.*;
import com.routeroad.shared.application.interfaces.*;
import com.routeroad.shared.application.service.*;
import com.routeroad.shared.api.dto.Actor;
import com.routeroad.shared.domain.*;
import org.junit.jupiter.api.*;
import org.junit.jupiter.api.condition.EnabledIfEnvironmentVariable;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.*;
import org.springframework.context.annotation.Bean;
import org.springframework.core.io.ClassPathResource;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.jdbc.datasource.init.ScriptUtils;
import org.springframework.test.annotation.DirtiesContext;
import org.springframework.test.context.*;
import javax.sql.DataSource;
import java.sql.Connection;
import java.time.Instant;
import java.util.*;
import java.util.concurrent.*;
import java.util.concurrent.atomic.AtomicInteger;
import static org.assertj.core.api.Assertions.*;

@SpringBootTest(properties = "routeroad.commands.worker.enabled=false")
@ActiveProfiles("local")
@EnabledIfEnvironmentVariable(named = "ROUTEROAD_REPOSITORY_TESTS", matches = "true")
@TestInstance(TestInstance.Lifecycle.PER_CLASS)
@DirtiesContext(classMode = DirtiesContext.ClassMode.AFTER_CLASS)
class BusinessCommandsPostgresTests {
    private static final String SCHEMA =
            "command_test_" + UUID.randomUUID().toString().replace("-", "");

    @DynamicPropertySource
    static void isolated(DynamicPropertyRegistry props) {
        String url = System.getenv("DB_URL");
        props.add(
                "spring.datasource.url",
                () -> url + (url.contains("?") ? "&" : "?") + "currentSchema=" + SCHEMA);
        props.add("spring.flyway.default-schema", () -> SCHEMA);
    }

    @TestConfiguration(proxyBeanMethods = false)
    static class Configuration {
        @Bean
        TestHandler testHandler(CommandDocuments documents, JdbcTemplate jdbc) {
            return new TestHandler(documents, jdbc);
        }
    }

    static class TestHandler implements CommandHandler {
        final CommandDocuments documents;
        final JdbcTemplate jdbc;
        final AtomicInteger computations = new AtomicInteger();
        volatile RuntimeException error;

        TestHandler(CommandDocuments documents, JdbcTemplate jdbc) {
            this.documents = documents;
            this.jdbc = jdbc;
        }

        public String type() {
            return "INFRA_TEST";
        }

        public Map<String, Object> resolve(
                LogicalCommand command, com.routeroad.shared.api.dto.Clock clock, Actor actor) {
            return Map.of("fixed", 42);
        }

        public Object compute(CommandRecord c) {
            computations.incrementAndGet();
            if (error != null) {
                throw error;
            }
            return "computed";
        }

        public Completion apply(
                CommandRecord c,
                Object value,
                Actor actor,
                com.routeroad.shared.api.dto.Clock clock) {
            jdbc.update(
                    "update service_order set client_name='Applied test command',version=version+1 where id=?",
                    id(0x300, 1));
            return new Completion(documents.tree(Map.of("ok", true)), clock);
        }
    }

    @Autowired DataSource dataSource;
    @Autowired JdbcTemplate jdbc;
    @Autowired BusinessCommandService commands;
    @Autowired CommandStore store;
    @Autowired TestHandler handler;

    private static UUID id(int group, int n) {
        return UUID.fromString("a0f8d%03x-0000-4000-8000-%012x".formatted(group, n));
    }

    private UUID generation() {
        return jdbc.queryForObject("select scenario_id from scenario_state", UUID.class);
    }

    private LogicalCommand input() {
        return new LogicalCommand("INFRA_TEST", generation(), null, Map.of("parameter", 42));
    }

    @BeforeEach
    void fixture() throws Exception {
        cleanup();
        handler.error = null;
        handler.computations.set(0);
        try (var c = dataSource.getConnection()) {
            ScriptUtils.executeSqlScript(c, new ClassPathResource("repository-fixtures.sql"));
        }
    }

    @AfterEach
    void cleanup() {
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
    void dropPrivateSchema() throws Exception {
        try (Connection c = dataSource.getConnection()) {
            c.setSchema("public");
            try (var s = c.createStatement()) {
                s.execute("drop schema " + SCHEMA + " cascade");
            }
        }
    }

    @Test
    void acceptanceAndExecutionAreDurableAndTerminalResultIsNotRepeated() {
        var key = UUID.randomUUID();
        var accepted = commands.accept(id(0x600, 1), key, input());
        assertThat(store.find(accepted.operationId()).orElseThrow().status())
                .isEqualTo(ApiCommandStatus.PENDING);
        assertThat(commands.accept(id(0x600, 1), key, input()).operationId())
                .isEqualTo(accepted.operationId());
        var lease = commands.claim(Set.of("INFRA_TEST")).orElseThrow();
        commands.execute(lease);
        commands.execute(lease);
        var c = store.find(accepted.operationId()).orElseThrow();
        assertThat(c.status()).isEqualTo(ApiCommandStatus.SUCCEEDED);
        assertThat(c.error()).isNull();
        assertThat(
                        jdbc.queryForObject(
                                "select version from service_order where id=?",
                                Long.class,
                                id(0x300, 1)))
                .isEqualTo(3);
        assertThat(commands.claim(Set.of("INFRA_TEST"))).isEmpty();
        assertThat(handler.computations).hasValue(1);
    }

    @Test
    void sameKeyWithDifferentContentIsConflictAndOldGenerationIsCheckedAfterDuplicate() {
        var key = UUID.randomUUID();
        var original = input();
        var accepted = commands.accept(id(0x600, 1), key, original);
        assertThatThrownBy(
                        () ->
                                commands.accept(
                                        id(0x600, 1),
                                        key,
                                        new LogicalCommand(
                                                "INFRA_TEST",
                                                generation(),
                                                null,
                                                Map.of("parameter", 43))))
                .isInstanceOfSatisfying(
                        CommandException.class,
                        e -> assertThat(e.code()).isEqualTo("IDEMPOTENCY_KEY_REUSED"));
        jdbc.update("delete from scenario_state");
        assertThat(commands.accept(id(0x600, 1), key, original).operationId())
                .isEqualTo(accepted.operationId());
        assertThatThrownBy(() -> commands.accept(id(0x600, 1), UUID.randomUUID(), original))
                .isInstanceOfSatisfying(
                        CommandException.class,
                        e -> assertThat(e.code()).isEqualTo("SCENARIO_RESET"));
    }

    @Test
    void concurrentIdenticalRequestsProduceOneCommand() throws Exception {
        var key = UUID.randomUUID();
        var input = input();
        var start = new CountDownLatch(1);
        try (var pool = Executors.newFixedThreadPool(2)) {
            Callable<UUID> action =
                    () -> {
                        start.await();
                        return commands.accept(id(0x600, 1), key, input).operationId();
                    };
            var a = pool.submit(action);
            var b = pool.submit(action);
            start.countDown();
            assertThat(a.get(10, TimeUnit.SECONDS)).isEqualTo(b.get(10, TimeUnit.SECONDS));
        }
        assertThat(
                        jdbc.queryForObject(
                                "select count(*) from api_command where idempotency_key=?",
                                Integer.class,
                                key))
                .isEqualTo(1);
    }

    @Test
    void systemAuthorUsesNullUniquenessAndRemainsIdempotent() {
        var key = UUID.randomUUID();
        var first = commands.accept(null, key, input());
        assertThat(commands.accept(null, key, input()).operationId())
                .isEqualTo(first.operationId());
        assertThat(store.find(first.operationId()).orElseThrow().actorId()).isNull();
    }

    @Test
    void expiredLeaseCanBeRecoveredWhileOldTokenCannotApply() {
        var accepted = commands.accept(id(0x600, 1), UUID.randomUUID(), input());
        var old = commands.claim(Set.of("INFRA_TEST")).orElseThrow();
        expire(accepted.operationId());
        var fresh = commands.claim(Set.of("INFRA_TEST")).orElseThrow();
        assertThat(fresh.token()).isNotEqualTo(old.token());
        assertThat(commands.apply(old, "old")).isFalse();
        assertThat(commands.heartbeat(old)).isFalse();
        assertThat(commands.heartbeat(fresh)).isTrue();
        commands.execute(fresh);
        assertThat(store.find(accepted.operationId()).orElseThrow().status())
                .isEqualTo(ApiCommandStatus.SUCCEEDED);
    }

    @Test
    void generationAndTerminalErrorsFenceLateApplication() {
        var accepted = commands.accept(id(0x600, 1), UUID.randomUUID(), input());
        var lease = commands.claim(Set.of("INFRA_TEST")).orElseThrow();
        jdbc.update("delete from scenario_state");
        assertThat(commands.apply(lease, "late")).isFalse();
        var c = store.find(accepted.operationId()).orElseThrow();
        assertThat(c.status()).isEqualTo(ApiCommandStatus.FAILED);
        assertThat(c.error().get("code").asString()).isEqualTo("SCENARIO_RESET");
        assertThat(
                        jdbc.queryForObject(
                                "select version from service_order where id=?",
                                Long.class,
                                id(0x300, 1)))
                .isEqualTo(2);
    }

    @Test
    void unexpectedExceptionIsSanitizedAndTechnicalRetryKeepsLogical() {
        var accepted = commands.accept(id(0x600, 1), UUID.randomUUID(), input());
        var lease = commands.claim(Set.of("INFRA_TEST")).orElseThrow();
        handler.error = new IllegalStateException("private secret");
        commands.execute(lease);
        var c = store.find(accepted.operationId()).orElseThrow();
        assertThat(c.status()).isEqualTo(ApiCommandStatus.FAILED);
        assertThat(c.error().toString()).doesNotContain("private secret");
        accepted = commands.accept(id(0x600, 1), UUID.randomUUID(), input());
        lease = commands.claim(Set.of("INFRA_TEST")).orElseThrow();
        handler.error = new RetryableCommandException();
        commands.execute(lease);
        c = store.find(accepted.operationId()).orElseThrow();
        assertThat(c.status()).isEqualTo(ApiCommandStatus.PENDING);
        assertThat(c.result()).isNull();
        assertThat(c.error()).isNull();
        assertThat(c.request().get("logical")).isEqualTo(lease.command().request().get("logical"));
    }

    private void expire(UUID id) {
        jdbc.update(
                "update api_command set request=jsonb_set(request,'{execution,lease_until}',to_jsonb('2000-01-01T00:00:00Z'::text)) where id=?",
                id);
    }
}
