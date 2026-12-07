package com.routeroad;

import com.routeroad.auth.application.service.AccountService;
import com.routeroad.shared.application.service.BusinessCommandService;
import com.routeroad.shared.application.interfaces.CommandStore;
import com.routeroad.shared.domain.ApiCommandStatus;
import com.routeroad.scenario.application.interfaces.*;
import com.routeroad.scenario.application.service.ScenarioBootstrapService;
import com.routeroad.scenario.infrastructure.repository.JpaScenarioWriter;
import com.routeroad.orders.infrastructure.entity.ServiceOrderEntity;
import jakarta.persistence.EntityManager;
import org.junit.jupiter.api.*;
import org.junit.jupiter.api.condition.EnabledIfEnvironmentVariable;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.*;
import org.springframework.boot.webmvc.test.autoconfigure.AutoConfigureMockMvc;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Primary;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.mock.web.MockHttpSession;
import org.springframework.test.annotation.DirtiesContext;
import org.springframework.test.context.*;
import org.springframework.test.context.bean.override.mockito.MockitoSpyBean;
import org.springframework.test.web.servlet.MockMvc;
import org.springframework.transaction.PlatformTransactionManager;
import org.springframework.transaction.support.*;
import tools.jackson.databind.json.JsonMapper;
import javax.sql.DataSource;
import java.time.*;
import java.util.*;
import java.util.concurrent.CopyOnWriteArrayList;
import java.util.function.Function;
import static org.assertj.core.api.Assertions.*;
import static org.mockito.Mockito.doAnswer;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.*;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.*;

@SpringBootTest(
        properties = {
            "routeroad.demo.enabled=true",
            "routeroad.demo.workday-start=08:00",
            "routeroad.demo.speed=0",
            "routeroad.commands.worker.enabled=false",
            "routeroad.demo.generator-config={\"n_orders\":2,\"n_couriers\":1}"
        })
@AutoConfigureMockMvc
@ActiveProfiles("local")
@EnabledIfEnvironmentVariable(named = "ROUTEROAD_REPOSITORY_TESTS", matches = "true")
@TestInstance(TestInstance.Lifecycle.PER_CLASS)
@DirtiesContext(classMode = DirtiesContext.ClassMode.AFTER_CLASS)
class ScenarioLifecyclePostgresTests {
    private static final String SCHEMA =
            "scenario_test_" + UUID.randomUUID().toString().replace("-", "");
    private static final LocalDate DATE = LocalDate.of(2099, 11, 9);
    private static final Instant START = Instant.parse("2099-11-09T01:00:00Z");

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
        @Primary
        ControlledGenerator controlledGenerator() {
            return new ControlledGenerator();
        }
    }

    static class ControlledGenerator implements ScenarioGeneratorClient {
        volatile Function<ScenarioGenerationRequest, GeneratedScenario> behavior =
                GeneratedScenarioFixture::generate;
        final List<ScenarioGenerationRequest> calls = new CopyOnWriteArrayList<>();

        public GeneratedScenario generate(ScenarioGenerationRequest request) {
            assertThat(TransactionSynchronizationManager.isActualTransactionActive()).isFalse();
            calls.add(request);
            return behavior.apply(request);
        }

        void reset() {
            calls.clear();
            behavior = GeneratedScenarioFixture::generate;
        }
    }

    record Client(MockHttpSession session, String token) {}

    @Autowired MockMvc mvc;
    @Autowired JsonMapper json;
    @Autowired AccountService accounts;
    @Autowired ScenarioBootstrapService bootstrap;
    @Autowired BusinessCommandService commands;
    @Autowired CommandStore store;
    @Autowired ControlledGenerator generator;
    @Autowired JdbcTemplate jdbc;
    @Autowired DataSource dataSource;
    @Autowired EntityManager entities;
    @Autowired PlatformTransactionManager transactions;
    @MockitoSpyBean JpaScenarioWriter writer;
    @MockitoSpyBean com.routeroad.scenario.config.DemoSettings settings;
    final String password = UUID.randomUUID().toString();
    UUID generation;

    @BeforeEach
    void setup() {
        cleanup();
        generator.reset();
        accounts.initializeDispatcher("lifecycle-dispatcher", password, "Диспетчер");
        generation = bootstrap.initialize(DATE, START);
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
        try (var c = dataSource.getConnection()) {
            c.setSchema("public");
            try (var s = c.createStatement()) {
                s.execute("drop schema " + SCHEMA + " cascade");
            }
        }
    }

    Client login(String login) throws Exception {
        var initial = mvc.perform(get("/api/me")).andExpect(status().isUnauthorized()).andReturn();
        var session = (MockHttpSession) initial.getRequest().getSession(false);
        var result =
                mvc.perform(
                                post("/api/auth/login")
                                        .session(session)
                                        .header("Origin", "http://localhost")
                                        .header(
                                                "X-CSRF-Token",
                                                initial.getResponse().getHeader("X-CSRF-Token"))
                                        .contentType("application/json")
                                        .content(
                                                json.writeValueAsString(
                                                        Map.of(
                                                                "login",
                                                                login,
                                                                "password",
                                                                password))))
                        .andExpect(status().isOk())
                        .andReturn();
        return new Client(
                session,
                json.readTree(result.getResponse().getContentAsString())
                        .get("csrf_token")
                        .asString());
    }

    UUID load(Client client, UUID key, Integer seed) throws Exception {
        var body = new LinkedHashMap<String, Object>();
        body.put("date", DATE.toString());
        if (seed != null) {
            body.put("seed", seed);
        }
        var result =
                mvc.perform(
                                post("/api/demo/scenarios")
                                        .session(client.session())
                                        .header("X-CSRF-Token", client.token())
                                        .header("X-Scenario-ID", generation)
                                        .header("Idempotency-Key", key)
                                        .contentType("application/json")
                                        .content(json.writeValueAsString(body)))
                        .andExpect(status().isAccepted())
                        .andExpect(jsonPath("$.clock.revision").isString())
                        .andReturn();
        var tree = json.readTree(result.getResponse().getContentAsString());
        assertThat(tree.size()).isEqualTo(2);
        return UUID.fromString(tree.get("operation_id").asString());
    }

    void executeLoad() {
        commands.execute(commands.claim(Set.of("SCENARIO_LOAD")).orElseThrow());
    }

    @Test
    void completeLoadReturnsContractResultAndAllExistingReads() throws Exception {
        var client = login("lifecycle-dispatcher");
        var op = load(client, UUID.randomUUID(), 42);
        mvc.perform(get("/api/operations/" + op).session(client.session()))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.status").value("pending"))
                .andExpect(jsonPath("$.result").isEmpty())
                .andExpect(jsonPath("$.error").isEmpty());
        executeLoad();
        assertThat(store.find(op).orElseThrow().status()).isEqualTo(ApiCommandStatus.SUCCEEDED);
        var result =
                mvc.perform(get("/api/operations/" + op).session(client.session()))
                        .andExpect(status().isOk())
                        .andExpect(jsonPath("$.status").value("succeeded"))
                        .andExpect(jsonPath("$.result.seed").value(42))
                        .andExpect(jsonPath("$.result.orders_count").value(2))
                        .andExpect(jsonPath("$.result.couriers_count").value(1))
                        .andExpect(jsonPath("$.clock.revision").value("2"))
                        .andExpect(jsonPath("$.clock.now").value(START.toString()))
                        .andReturn();
        assertThat(json.readTree(result.getResponse().getContentAsString()).size()).isEqualTo(5);
        assertThat(result.getResponse().getContentAsString())
                .doesNotContain("request_hash", "lease", "token", "password", "execution");
        mvc.perform(get("/api/orders").session(client.session()))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.total").value(2))
                .andExpect(jsonPath("$.items[0].version").value("1"))
                .andExpect(jsonPath("$.items[0].assignment").isEmpty());
        mvc.perform(get("/api/couriers").session(client.session()))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.total").value(1))
                .andExpect(jsonPath("$.items[0].login").doesNotExist());
        assertThat(
                        jdbc.queryForObject(
                                "select count(*) from app_user where role='REPRESENTATIVE'",
                                Integer.class))
                .isZero();
        mvc.perform(get("/api/workday").session(client.session()))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.counts.orders_total").value(2));
        assertThat(
                        jdbc.queryForList(
                                "select number from service_order order by number", String.class))
                .containsExactly("RR-20991109-000001", "RR-20991109-000002");
        accounts.rename("lifecycle-dispatcher", "Новое имя");
        mvc.perform(get("/api/history").session(client.session()))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.items[0].actor.name").value("Диспетчер"));
    }

    @Test
    void serverSeedIsChosenOnceAndSameKeyNeverCallsGeneratorTwice() throws Exception {
        var client = login("lifecycle-dispatcher");
        var key = UUID.randomUUID();
        var op = load(client, key, null);
        assertThat(load(client, key, null)).isEqualTo(op);
        executeLoad();
        var result = store.find(op).orElseThrow();
        int selected = result.result().get("seed").asInt();
        assertThat(generator.calls).hasSize(1);
        assertThat(generator.calls.getFirst().seed()).isEqualTo(selected);
        // После загрузки ревизия уже равна 2. Повторяем исходную команду через сервис.
        var input =
                new com.routeroad.shared.domain.LogicalCommand(
                        "SCENARIO_LOAD",
                        generation,
                        null,
                        new LinkedHashMap<>(Map.of("date", DATE.toString())));
        var logical = new LinkedHashMap<>(input.parameters());
        logical.put("seed", null);
        var actor = accounts.current("lifecycle-dispatcher");
        assertThat(
                        commands.accept(
                                        actor.id(),
                                        key,
                                        new com.routeroad.shared.domain.LogicalCommand(
                                                "SCENARIO_LOAD", generation, null, logical))
                                .operationId())
                .isEqualTo(op);
        assertThat(generator.calls).hasSize(1);
    }

    @Test
    void zeroOrderScenarioIsLoadedAndCannotBeOverwritten() throws Exception {
        // Общий импорт допускает сценарий без заявок. Число заявок в ответе по-прежнему проверяется.
        var config = new LinkedHashMap<>(settings.generatorConfig());
        config.put("n_orders", 0);
        org.mockito.Mockito.doReturn(config).when(settings).generatorConfig();
        generator.behavior =
                r ->
                        GeneratedScenarioFixture.withOrders(
                                GeneratedScenarioFixture.generate(r), List.of());
        var client = login("lifecycle-dispatcher");
        var op = load(client, UUID.randomUUID(), 0);
        executeLoad();
        assertThat(store.find(op).orElseThrow().result().get("orders_count").asInt()).isZero();
        assertThat(jdbc.queryForObject("select seed from scenario_state", Integer.class)).isZero();
        mvc.perform(
                        post("/api/demo/scenarios")
                                .session(client.session())
                                .header("X-CSRF-Token", client.token())
                                .header("X-Scenario-ID", generation)
                                .header("Idempotency-Key", UUID.randomUUID())
                                .contentType("application/json")
                                .content("{\"date\":\"2099-11-09\"}"))
                .andExpect(status().isConflict());
        assertThat(generator.calls).hasSize(1);
    }

    @Test
    void anotherPendingLoadIsRejectedBeforeItsGeneratorRuns() throws Exception {
        var client = login("lifecycle-dispatcher");
        load(client, UUID.randomUUID(), 42);
        mvc.perform(
                        post("/api/demo/scenarios")
                                .session(client.session())
                                .header("X-CSRF-Token", client.token())
                                .header("X-Scenario-ID", generation)
                                .header("Idempotency-Key", UUID.randomUUID())
                                .contentType("application/json")
                                .content("{\"date\":\"2099-11-09\"}"))
                .andExpect(status().isConflict());
        assertThat(generator.calls).isEmpty();
    }

    @Test
    void invalidGeneratedResponseFailsWithoutAnySubjectData() throws Exception {
        generator.behavior =
                r -> {
                    var s = GeneratedScenarioFixture.generate(r);
                    return new GeneratedScenario(
                            r.date().plusDays(1),
                            r.seed(),
                            s.config(),
                            s.offices(),
                            s.couriers(),
                            s.orders());
                };
        var client = login("lifecycle-dispatcher");
        var op = load(client, UUID.randomUUID(), 42);
        executeLoad();
        assertFailedAndEmpty(op, "INVALID_GENERATED_SCENARIO");
    }

    @Test
    void technicalErrorDoesNotExposeSecrets() throws Exception {
        generator.behavior =
                r -> {
                    throw new IllegalStateException("private generator password");
                };
        var client = login("lifecycle-dispatcher");
        var op = load(client, UUID.randomUUID(), 42);
        executeLoad();
        assertFailedAndEmpty(op, "INTERNAL_ERROR");
        mvc.perform(get("/api/operations/" + op).session(client.session()))
                .andExpect(status().isOk())
                .andExpect(
                        content()
                                .string(
                                        org.hamcrest.Matchers.not(
                                                org.hamcrest.Matchers.containsString(
                                                        "private generator"))));
    }

    @Test
    void sqlFailureAfterAllInsertsRollsBackScenarioAndClock() throws Exception {
        doAnswer(
                        call -> {
                            call.callRealMethod();
                            throw new IllegalStateException("forced after insert");
                        })
                .when(
                        (JpaScenarioWriter)
                                org.springframework.test.util.AopTestUtils.getUltimateTargetObject(
                                        writer))
                .load(
                        org.mockito.ArgumentMatchers.any(),
                        org.mockito.ArgumentMatchers.any(),
                        org.mockito.ArgumentMatchers.any(),
                        org.mockito.ArgumentMatchers.any(),
                        org.mockito.ArgumentMatchers.anyDouble(),
                        org.mockito.ArgumentMatchers.anyString());
        var client = login("lifecycle-dispatcher");
        var op = load(client, UUID.randomUUID(), 42);
        executeLoad();
        assertFailedAndEmpty(op, "INTERNAL_ERROR");
        assertThat(jdbc.queryForObject("select revision from scenario_state", Long.class))
                .isEqualTo(1);
    }

    @Test
    void importedVersionOneSupportsFurtherJpaOptimisticLocking() throws Exception {
        var client = login("lifecycle-dispatcher");
        load(client, UUID.randomUUID(), 42);
        executeLoad();
        var id = GeneratedScenarioFixture.id(42, "order1");
        var tx = new TransactionTemplate(transactions);
        var detached = tx.execute(s -> entities.find(ServiceOrderEntity.class, id));
        assertThat(detached.getVersion()).isEqualTo(1);
        tx.executeWithoutResult(
                s -> {
                    var managed = entities.find(ServiceOrderEntity.class, id);
                    rename(managed, "Changed through Hibernate");
                    entities.flush();
                    assertThat(managed.getVersion()).isEqualTo(2);
                });
        rename(detached, "Stale update");
        assertThatThrownBy(
                        () ->
                                tx.executeWithoutResult(
                                        s -> {
                                            entities.merge(detached);
                                            entities.flush();
                                        }))
                .isInstanceOfAny(
                        jakarta.persistence.OptimisticLockException.class,
                        org.springframework.orm.ObjectOptimisticLockingFailureException.class);
        assertThat(
                        jdbc.queryForObject(
                                "select client_name from service_order where id=?",
                                String.class,
                                id))
                .isEqualTo("Changed through Hibernate");
    }

    @Test
    void invalidBodiesHeadersAndCsrfHaveExistingErrorFormat() throws Exception {
        mvc.perform(post("/api/demo/scenarios")).andExpect(status().isForbidden());
        var client = login("lifecycle-dispatcher");
        for (String body :
                List.of(
                        "{}",
                        "{\"date\":\"2099-02-30\"}",
                        "{\"date\":\"2099-11-09\",\"seed\":1.5}",
                        "{\"date\":\"2099-11-09\",\"seed\":\"42\"}",
                        "{\"date\":\"2099-11-09\",\"role\":\"dispatcher\"}")) {
            mvc.perform(
                            post("/api/demo/scenarios")
                                    .session(client.session())
                                    .header("X-CSRF-Token", client.token())
                                    .header("X-Scenario-ID", generation)
                                    .header("Idempotency-Key", UUID.randomUUID())
                                    .contentType("application/json")
                                    .content(body))
                    .andExpect(status().isBadRequest());
        }
        mvc.perform(
                        post("/api/demo/scenarios")
                                .session(client.session())
                                .header("X-CSRF-Token", client.token())
                                .contentType("application/json")
                                .content("{\"date\":\"2099-11-09\"}"))
                .andExpect(status().isBadRequest());
    }

    @Test
    void operationsRequireSessionAndRepresentativeOwnership() throws Exception {
        var client = login("lifecycle-dispatcher");
        var op = load(client, UUID.randomUUID(), 42);
        executeLoad();
        var representative =
                accounts.register(
                        generation,
                        "new-representative",
                        password,
                        "Представитель",
                        GeneratedScenarioFixture.id(42, "courier"));
        var rep = login("new-representative");
        mvc.perform(get("/api/operations/" + op).session(rep.session()))
                .andExpect(status().isNotFound());
        mvc.perform(get("/api/operations/" + UUID.randomUUID()).session(client.session()))
                .andExpect(status().isNotFound());
        mvc.perform(get("/api/operations/" + op)).andExpect(status().isUnauthorized());
        UUID own = UUID.randomUUID();
        jdbc.update(
                "insert into api_command(id,scenario_id,actor_id,idempotency_key,type,request_hash,request,status,result,created_at,updated_at) values(?,?,?,?, 'FUTURE_TEST','hash','{}','SUCCEEDED','{}','2099-11-09T01:00Z','2099-11-09T01:00Z')",
                own,
                generation,
                representative.id(),
                UUID.randomUUID());
        mvc.perform(get("/api/operations/" + own).session(rep.session()))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.status").value("succeeded"));
        mvc.perform(
                        post("/api/demo/scenarios")
                                .session(rep.session())
                                .header("X-CSRF-Token", rep.token())
                                .header("X-Scenario-ID", generation)
                                .header("Idempotency-Key", UUID.randomUUID())
                                .contentType("application/json")
                                .content("{\"date\":\"2099-11-09\"}"))
                .andExpect(status().isForbidden());
    }

    UUID reset(Client client, UUID key, UUID expectedGeneration) throws Exception {
        var response =
                mvc.perform(
                                post("/api/demo/reset")
                                        .session(client.session())
                                        .header("X-CSRF-Token", client.token())
                                        .header("X-Scenario-ID", expectedGeneration)
                                        .header("Idempotency-Key", key))
                        .andExpect(status().isAccepted())
                        .andReturn();
        return UUID.fromString(
                json.readTree(response.getResponse().getContentAsString())
                        .get("operation_id")
                        .asString());
    }

    void executeReset() {
        commands.execute(commands.claim(Set.of("SCENARIO_RESET")).orElseThrow());
    }

    @Test
    void resetRemovesRepresentativesAndDayCommandsAndPreservesDispatchersAndSequences()
            throws Exception {
        jdbc.update("delete from scenario_state");
        try (var c = dataSource.getConnection()) {
            org.springframework.jdbc.datasource.init.ScriptUtils.executeSqlScript(
                    c,
                    new org.springframework.core.io.ClassPathResource("repository-fixtures.sql"));
        }
        generation = jdbc.queryForObject("select scenario_id from scenario_state", UUID.class);
        jdbc.update("update scenario_state set speed=0");
        jdbc.update("update api_command set scenario_id=? where status='PENDING'", generation);
        jdbc.update("update alert set scope='COURIER_DAY' where status='OPEN'");
        jdbc.update(
                "insert into alert_order(alert_id,order_id,status) select id,cast('a0f8d300-0000-4000-8000-000000000002' as uuid),'PENDING' from alert where status='OPEN'");
        jdbc.update(
                "update app_user set password_hash=(select password_hash from app_user where login='lifecycle-dispatcher') where role='REPRESENTATIVE'");
        var representative = login("repo-representative");
        var dispatcher = login("lifecycle-dispatcher");
        var otherDispatcher = login("lifecycle-dispatcher");
        UUID legacyAccountId = UUID.randomUUID();
        jdbc.update(
                """
                insert into app_user(id, login, name, password_hash, role, enabled)
                select ?, 'legacy-disabled', name, password_hash, 'REPRESENTATIVE', false
                from app_user where login = 'repo-representative'
                """,
                legacyAccountId);
        jdbc.update(
                """
                insert into api_command(id, scenario_id, actor_id, idempotency_key, type, request_hash,
                                        request, status, result, created_at, updated_at)
                values (?, ?, ?, ?, 'REPO_PROBE', repeat('b', 64), '{}', 'SUCCEEDED', '{}', now(), now())
                """,
                UUID.randomUUID(),
                UUID.randomUUID(),
                legacyAccountId,
                UUID.randomUUID());
        var usersBefore =
                jdbc.queryForList(
                        "select id,md5(login||name||role||password_hash) as identity from app_user where role='DISPATCHER' order by id");
        jdbc.queryForObject("select nextval('planning_run_plan_version_seq')", Long.class);
        var planning =
                jdbc.queryForMap("select last_value,is_called from planning_run_plan_version_seq");
        var activation =
                jdbc.queryForMap("select last_value,is_called from business_event_activation_seq");
        var oldEvents = jdbc.queryForList("select id from business_event", UUID.class);
        var op = reset(dispatcher, UUID.randomUUID(), generation);
        executeReset();
        var completed = store.find(op).orElseThrow();
        assertThat(completed.status()).isEqualTo(ApiCommandStatus.SUCCEEDED);
        UUID next = UUID.fromString(completed.result().get("scenario_id").asString());
        assertThat(next).isNotEqualTo(generation);
        assertThat(jdbc.queryForObject("select scenario_id from scenario_state", UUID.class))
                .isEqualTo(next);
        for (String table :
                List.of(
                        "office",
                        "courier",
                        "service_order",
                        "planning_run",
                        "route",
                        "route_stop",
                        "assignment",
                        "alert",
                        "alert_order")) {
            assertThat(jdbc.queryForObject("select count(*) from " + table, Integer.class))
                    .as(table)
                    .isZero();
        }
        assertThat(
                        jdbc.queryForList(
                                "select id,md5(login||name||role||password_hash) as identity from app_user where role='DISPATCHER' order by id"))
                .isEqualTo(usersBefore);
        assertThat(
                        jdbc.queryForObject(
                                "select count(*) from app_user where role='REPRESENTATIVE'",
                                Integer.class))
                .isZero();
        assertThat(
                        jdbc.queryForObject(
                                "select bool_and(enabled and courier_id is null) from app_user where role='DISPATCHER'",
                                Boolean.class))
                .isTrue();
        assertThat(
                        jdbc.queryForObject(
                                "select count(*) from api_command where type='REPO_PROBE'",
                                Integer.class))
                .isZero();
        assertThat(
                        jdbc.queryForMap(
                                "select last_value,is_called from planning_run_plan_version_seq"))
                .isEqualTo(planning);
        assertThat(
                        jdbc.queryForMap(
                                "select last_value,is_called from business_event_activation_seq"))
                .isEqualTo(activation);
        assertThat(jdbc.queryForList("select id from business_event", UUID.class))
                .doesNotContainAnyElementsOf(oldEvents)
                .hasSize(1);
        assertThat(jdbc.queryForObject("select type from business_event", String.class))
                .isEqualTo("SCENARIO_RESET");
        for (String path : List.of("orders", "couriers", "alerts")) {
            mvc.perform(get("/api/" + path).session(dispatcher.session()))
                    .andExpect(status().isOk())
                    .andExpect(jsonPath("$.items").isEmpty());
        }
        mvc.perform(get("/api/workday").session(otherDispatcher.session()))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.counts.orders_total").value(0))
                .andExpect(jsonPath("$.has_routes").value(false));
        mvc.perform(get("/api/workday/map").session(dispatcher.session()))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.orders").isEmpty())
                .andExpect(jsonPath("$.routes").isEmpty());
        mvc.perform(get("/api/history").session(dispatcher.session()))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.total").value(1));
        mvc.perform(get("/api/me").session(representative.session()))
                .andExpect(status().isUnauthorized());
        assertThat(representative.session().isInvalid()).isTrue();
        mvc.perform(get("/api/operations/" + op).session(dispatcher.session()))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.clock.scenario_id").value(next.toString()));
    }

    @Test
    void repeatedLostResetReturnsGenerationBEvenWhenCurrentGenerationIsC() throws Exception {
        var dispatcher = login("lifecycle-dispatcher");
        var key = UUID.randomUUID();
        var original = generation;
        var first = reset(dispatcher, key, original);
        executeReset();
        var b =
                UUID.fromString(
                        store.find(first).orElseThrow().result().get("scenario_id").asString());
        assertThat(reset(dispatcher, key, original)).isEqualTo(first);
        var second = reset(dispatcher, UUID.randomUUID(), b);
        executeReset();
        var c =
                UUID.fromString(
                        store.find(second).orElseThrow().result().get("scenario_id").asString());
        assertThat(c).isNotEqualTo(b);
        assertThat(reset(dispatcher, key, original)).isEqualTo(first);
        assertThat(jdbc.queryForObject("select scenario_id from scenario_state", UUID.class))
                .isEqualTo(c);
        mvc.perform(get("/api/operations/" + first).session(dispatcher.session()))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.result.scenario_id").value(b.toString()))
                .andExpect(jsonPath("$.clock.scenario_id").value(b.toString()));
        mvc.perform(
                        post("/api/demo/reset")
                                .session(dispatcher.session())
                                .header("X-CSRF-Token", dispatcher.token())
                                .header("X-Scenario-ID", c)
                                .header("Idempotency-Key", key))
                .andExpect(status().isConflict())
                .andExpect(jsonPath("$.error.code").value("IDEMPOTENCY_KEY_REUSED"));
        mvc.perform(
                        post("/api/demo/reset")
                                .session(dispatcher.session())
                                .header("X-CSRF-Token", dispatcher.token())
                                .header("X-Scenario-ID", original)
                                .header("Idempotency-Key", UUID.randomUUID()))
                .andExpect(status().isConflict())
                .andExpect(jsonPath("$.error.code").value("SCENARIO_RESET"));
    }

    @Test
    void lateGenerationWithRepeatedUuidAndDateCannotContaminateNewGeneration() throws Exception {
        var dispatcher = login("lifecycle-dispatcher");
        var oldGeneration = generation;
        var load = load(dispatcher, UUID.randomUUID(), 42);
        var oldLease = commands.claim(Set.of("SCENARIO_LOAD")).orElseThrow();
        var generated =
                generator.generate(
                        new ScenarioGenerationRequest(DATE, 42, Map.of("algorithm", "greedy")));
        var reset = reset(dispatcher, UUID.randomUUID(), generation);
        executeReset();
        var next =
                UUID.fromString(
                        store.find(reset).orElseThrow().result().get("scenario_id").asString());
        assertThat(store.find(load).orElseThrow().error().get("code").asString())
                .isEqualTo("SCENARIO_RESET");
        assertThat(commands.apply(oldLease, json.valueToTree(generated))).isFalse();
        mvc.perform(get("/api/operations/" + load).session(dispatcher.session()))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.status").value("failed"))
                .andExpect(jsonPath("$.clock.scenario_id").value(oldGeneration.toString()));
        generation = next;
        var newLoad = load(dispatcher, UUID.randomUUID(), 42);
        executeLoad();
        assertThat(store.find(newLoad).orElseThrow().status())
                .isEqualTo(ApiCommandStatus.SUCCEEDED);
        assertThat(commands.apply(oldLease, json.valueToTree(generated))).isFalse();
        assertThat(jdbc.queryForList("select id from service_order", UUID.class))
                .containsExactlyInAnyOrder(
                        GeneratedScenarioFixture.id(42, "order1"),
                        GeneratedScenarioFixture.id(42, "order2"));
        assertThat(
                        jdbc.queryForObject(
                                "select count(*) from business_event where type='DATA_LOADED'",
                                Integer.class))
                .isEqualTo(1);
    }

    @Test
    void reusedLoginKeepsOldSessionInvalidAfterRegeneratingCourierUuid() throws Exception {
        var dispatcher = login("lifecycle-dispatcher");
        load(dispatcher, UUID.randomUUID(), 42);
        executeLoad();
        UUID courier = GeneratedScenarioFixture.id(42, "courier");
        var old = accounts.register(generation, "retired", password, "Прежний", courier);
        var rep = login("retired");
        var reset = reset(dispatcher, UUID.randomUUID(), generation);
        executeReset();
        generation =
                UUID.fromString(
                        store.find(reset).orElseThrow().result().get("scenario_id").asString());
        load(dispatcher, UUID.randomUUID(), 42);
        executeLoad();
        var initial = mvc.perform(get("/api/me")).andReturn();
        mvc.perform(
                        post("/api/auth/login")
                                .session((MockHttpSession) initial.getRequest().getSession(false))
                                .header("Origin", "http://localhost")
                                .header(
                                        "X-CSRF-Token",
                                        initial.getResponse().getHeader("X-CSRF-Token"))
                                .contentType("application/json")
                                .content(
                                        json.writeValueAsString(
                                                Map.of("login", "retired", "password", password))))
                .andExpect(status().isUnauthorized());
        var fresh = accounts.register(generation, "retired", password, "Новый", courier);
        assertThat(fresh.id()).isNotEqualTo(old.id());
        assertThat(
                        jdbc.queryForObject(
                                "select count(*) from app_user where id=?",
                                Integer.class,
                                old.id()))
                .isZero();
        mvc.perform(get("/api/couriers/" + courier + "/schedule").session(rep.session()))
                .andExpect(status().isUnauthorized());
        mvc.perform(
                        get("/api/couriers/" + courier + "/schedule")
                                .session(login("retired").session()))
                .andExpect(status().isOk());
        mvc.perform(get("/api/me").session(dispatcher.session()))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.enabled").doesNotExist());
    }

    @Test
    void resetFailureRollsBackDeletionAndInvalidation() throws Exception {
        var dispatcher = login("lifecycle-dispatcher");
        load(dispatcher, UUID.randomUUID(), 42);
        executeLoad();
        var representative =
                accounts.register(
                        generation,
                        "retained",
                        password,
                        "Остаётся",
                        GeneratedScenarioFixture.id(42, "courier"));
        var before =
                jdbc.queryForList(
                        "select to_jsonb(o)::text from service_order o order by id", String.class);
        doAnswer(
                        call -> {
                            call.callRealMethod();
                            throw new IllegalStateException("forced reset rollback");
                        })
                .when(
                        (JpaScenarioWriter)
                                org.springframework.test.util.AopTestUtils.getUltimateTargetObject(
                                        writer))
                .replaceEmpty(
                        org.mockito.ArgumentMatchers.any(),
                        org.mockito.ArgumentMatchers.any(),
                        org.mockito.ArgumentMatchers.any(),
                        org.mockito.ArgumentMatchers.any(),
                        org.mockito.ArgumentMatchers.any(),
                        org.mockito.ArgumentMatchers.anyLong());
        var op = reset(dispatcher, UUID.randomUUID(), generation);
        executeReset();
        assertThat(store.find(op).orElseThrow().status()).isEqualTo(ApiCommandStatus.FAILED);
        assertThat(
                        jdbc.queryForList(
                                "select to_jsonb(o)::text from service_order o order by id",
                                String.class))
                .isEqualTo(before);
        assertThat(jdbc.queryForObject("select scenario_id from scenario_state", UUID.class))
                .isEqualTo(generation);
        assertThat(
                        jdbc.queryForObject(
                                "select enabled from app_user where id=?",
                                Boolean.class,
                                representative.id()))
                .isTrue();
        assertThat(
                        jdbc.queryForObject(
                                "select count(*) from business_event where type='DATA_LOADED'",
                                Integer.class))
                .isEqualTo(1);
        assertThat(
                        jdbc.queryForObject(
                                "select count(*) from business_event where type='SCENARIO_RESET'",
                                Integer.class))
                .isZero();
    }

    private void assertFailedAndEmpty(UUID id, String code) {
        var c = store.find(id).orElseThrow();
        assertThat(c.status()).isEqualTo(ApiCommandStatus.FAILED);
        assertThat(c.result()).isNull();
        assertThat(c.error().get("code").asString()).isEqualTo(code);
        for (String table : List.of("office", "courier", "service_order", "business_event")) {
            assertThat(jdbc.queryForObject("select count(*) from " + table, Integer.class))
                    .isZero();
        }
        assertThat(jdbc.queryForObject("select seed from scenario_state", Integer.class)).isNull();
    }

    private static void rename(ServiceOrderEntity value, String name) {
        try {
            var field = ServiceOrderEntity.class.getDeclaredField("clientName");
            field.setAccessible(true);
            field.set(value, name);
        } catch (ReflectiveOperationException e) {
            throw new AssertionError(e);
        }
    }
}
