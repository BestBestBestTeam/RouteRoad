package com.routeroad;

import com.routeroad.simulation.application.service.ScenarioBootstrapService;
import com.routeroad.simulation.infrastructure.bootstrap.ScenarioBootstrap;
import com.routeroad.workday.application.service.WorkdayService;
import org.junit.jupiter.api.*;
import org.junit.jupiter.api.condition.EnabledIfEnvironmentVariable;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.context.ApplicationContext;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.test.annotation.DirtiesContext;
import org.springframework.test.context.*;
import javax.sql.DataSource;
import java.time.*;
import java.util.*;
import java.util.concurrent.*;
import static org.assertj.core.api.Assertions.*;

@SpringBootTest(
        properties = {"routeroad.demo.enabled=true", "routeroad.commands.worker.enabled=false"})
@ActiveProfiles("local")
@EnabledIfEnvironmentVariable(named = "ROUTEROAD_REPOSITORY_TESTS", matches = "true")
@TestInstance(TestInstance.Lifecycle.PER_CLASS)
@DirtiesContext(classMode = DirtiesContext.ClassMode.AFTER_CLASS)
class ScenarioBootstrapPostgresTests {
    private static final String SCHEMA =
            "bootstrap_test_" + UUID.randomUUID().toString().replace("-", "");
    private static final LocalDate DATE = LocalDate.of(2099, 11, 9);
    private static final Instant START = Instant.parse("2099-11-09T02:00:00Z");

    @DynamicPropertySource
    static void isolated(DynamicPropertyRegistry props) {
        String url = System.getenv("DB_URL");
        props.add(
                "spring.datasource.url",
                () -> url + (url.contains("?") ? "&" : "?") + "currentSchema=" + SCHEMA);
        props.add("spring.flyway.default-schema", () -> SCHEMA);
    }

    @Autowired ScenarioBootstrapService bootstrap;
    @Autowired JdbcTemplate jdbc;
    @Autowired DataSource dataSource;
    @Autowired WorkdayService workday;
    @Autowired ApplicationContext context;

    @AfterEach
    void cleanup() {
        assertThat(jdbc.queryForObject("select current_schema()", String.class)).isEqualTo(SCHEMA);
        jdbc.update("delete from scenario_state");
        jdbc.update("delete from office");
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

    @Test
    void bootstrapOffPreservesMissingScenarioResponse() {
        assertThat(context.getBeansOfType(ScenarioBootstrap.class)).isEmpty();
        assertThatThrownBy(() -> workday.get(null))
                .isInstanceOf(
                        com.routeroad.simulation.application.exception
                                .ScenarioNotInitializedException.class);
        assertThat(jdbc.queryForObject("select count(*) from scenario_state", Integer.class))
                .isZero();
    }

    @Test
    void explicitBootstrapCreatesOnlyPausedEmptyGeneration() {
        var id = bootstrap.initialize(DATE, START);
        var view = workday.get(null);
        assertThat(view.date()).isEqualTo(DATE);
        assertThat(view.clock().scenarioId()).isEqualTo(id);
        assertThat(view.clock().now()).isEqualTo(START);
        assertThat(view.clock().speed()).isZero();
        assertThat(view.clock().revision()).isEqualTo(1);
        assertThat(view.algorithm()).isEqualTo("greedy");
        assertThat(view.hasRoutes()).isFalse();
        assertThat(view.offices()).isEmpty();
        assertThat(view.counts().ordersTotal()).isZero();
        assertThat(view.counts().couriersTotal()).isZero();
    }

    @Test
    void repeatedPreparationPreservesEveryExistingValue() {
        var id = bootstrap.initialize(DATE, START);
        var before = jdbc.queryForList("select * from scenario_state");
        assertThat(bootstrap.initialize(DATE.plusDays(1), START.plusSeconds(86400))).isEqualTo(id);
        assertThat(jdbc.queryForList("select * from scenario_state")).isEqualTo(before);
    }

    @Test
    void concurrentPreparationCreatesExactlyOneGeneration() throws Exception {
        try (var pool = Executors.newFixedThreadPool(2)) {
            var start = new CountDownLatch(1);
            Callable<UUID> action =
                    () -> {
                        start.await();
                        return bootstrap.initialize(DATE, START);
                    };
            var a = pool.submit(action);
            var b = pool.submit(action);
            start.countDown();
            assertThat(a.get(10, TimeUnit.SECONDS)).isEqualTo(b.get(10, TimeUnit.SECONDS));
        }
        assertThat(jdbc.queryForObject("select count(*) from scenario_state", Integer.class))
                .isEqualTo(1);
    }

    @Test
    void subjectDataWithoutScenarioIsNotAdoptedOrDeleted() {
        jdbc.update(
                "insert into office(id,name,address,lat,lon) values(?,'Existing','Address',55,82)",
                UUID.randomUUID());
        assertThatThrownBy(() -> bootstrap.initialize(DATE, START))
                .isInstanceOf(IllegalStateException.class);
        assertThat(jdbc.queryForObject("select count(*) from office", Integer.class)).isEqualTo(1);
        assertThat(jdbc.queryForObject("select count(*) from scenario_state", Integer.class))
                .isZero();
    }

    @Test
    void invalidAnchorDoesNotPartiallyPrepareScenario() {
        assertThatThrownBy(() -> bootstrap.initialize(DATE, START.plusSeconds(86400)))
                .isInstanceOf(IllegalArgumentException.class);
        assertThat(jdbc.queryForObject("select count(*) from scenario_state", Integer.class))
                .isZero();
    }
}
