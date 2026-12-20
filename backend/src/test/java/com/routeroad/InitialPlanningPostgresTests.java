package com.routeroad;

import com.routeroad.auth.application.service.AccountService;
import com.routeroad.execution.application.service.BusinessEventWriter;
import com.routeroad.execution.domain.BusinessEventType;
import com.routeroad.planning.application.interfaces.*;
import com.routeroad.planning.application.service.InitialPlanningOperation;
import com.routeroad.scenario.application.interfaces.*;
import com.routeroad.scenario.application.service.*;
import com.routeroad.shared.api.dto.Actor;
import com.routeroad.shared.application.CommandDocuments;
import com.routeroad.shared.application.interfaces.CommandStore;
import com.routeroad.shared.application.service.BusinessCommandService;
import com.routeroad.shared.domain.*;
import com.sun.net.httpserver.HttpServer;
import java.net.*;
import java.net.http.*;
import java.nio.charset.StandardCharsets;
import java.time.*;
import java.util.*;
import java.util.concurrent.*;
import java.util.concurrent.atomic.AtomicInteger;
import java.util.function.Function;
import javax.sql.DataSource;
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
import org.springframework.transaction.PlatformTransactionManager;
import org.springframework.transaction.support.TransactionTemplate;
import tools.jackson.databind.JsonNode;
import tools.jackson.databind.json.JsonMapper;
import static org.assertj.core.api.Assertions.*;
import static org.mockito.ArgumentMatchers.*;
import static org.mockito.Mockito.*;

/** Реальный Java HTTP + production RestClient + PostgreSQL. TCP-сервис и writer строго тестовые, не Python. */
@SpringBootTest(webEnvironment=SpringBootTest.WebEnvironment.RANDOM_PORT, properties={
    "routeroad.planning.enabled=true", "routeroad.commands.worker.enabled=false", "routeroad.reassignment.enabled=true",
    "routeroad.demo.enabled=true", "routeroad.demo.workday-start=08:00",
    "routeroad.planning.read-timeout=PT5S", "routeroad.planning.callback-token=planning-test-secret-at-least-32-characters"
})
@ActiveProfiles("local")
@EnabledIfEnvironmentVariable(named="ROUTEROAD_REPOSITORY_TESTS", matches="true")
@TestInstance(TestInstance.Lifecycle.PER_CLASS)
@DirtiesContext(classMode=DirtiesContext.ClassMode.AFTER_CLASS)
class InitialPlanningPostgresTests {
    private static final String SCHEMA = "initial_planning_" + UUID.randomUUID().toString().replace("-", "");
    private static final LocalDate DATE = LocalDate.of(2099,11,9);
    private static final Instant NOW = Instant.parse("2099-11-09T01:00:00Z");
    private static final JsonMapper JSON = JsonMapper.builder().build();
    private static final String SECRET = "planning-test-secret-at-least-32-characters";
    private static HttpServer server;
    private static ExecutorService serverThreads;
    private static volatile Function<Call, Reply> behavior;
    private static volatile Function<ReassignmentClient.Request, Reply> recalculation;
    private static final List<Call> CALLS = new CopyOnWriteArrayList<>();
    record Call(AssignRequest request, UUID scenario, UUID token) {}
    record Reply(int status, String body) {}

    @DynamicPropertySource static void configure(DynamicPropertyRegistry props) throws Exception {
        String url = System.getenv("DB_URL");
        props.add("spring.datasource.url", () -> url + (url.contains("?")?"&":"?") + "currentSchema=" + SCHEMA);
        props.add("spring.flyway.default-schema", () -> SCHEMA);
        server = HttpServer.create(new InetSocketAddress(InetAddress.getLoopbackAddress(),0),0);
        serverThreads = Executors.newVirtualThreadPerTaskExecutor();
        server.setExecutor(serverThreads);
        server.createContext("/assign", exchange -> {
            try {
                var request = JSON.readValue(exchange.getRequestBody().readAllBytes(), AssignRequest.class);
                var call = new Call(request, UUID.fromString(exchange.getRequestHeaders().getFirst("X-Scenario-ID")),
                        UUID.fromString(exchange.getRequestHeaders().getFirst("X-Execution-Token")));
                CALLS.add(call);
                var reply = behavior.apply(call);
                byte[] bytes = reply.body().getBytes(StandardCharsets.UTF_8);
                exchange.getResponseHeaders().set("Content-Type","application/json");
                exchange.sendResponseHeaders(reply.status(),bytes.length);
                exchange.getResponseBody().write(bytes);
            } finally { exchange.close(); }
        });
        server.createContext("/reassign", exchange -> {
            try (exchange) {
                var request = JSON.readValue(exchange.getRequestBody().readAllBytes(), ReassignmentClient.Request.class);
                var reply = recalculation.apply(request);
                byte[] bytes = reply.body().getBytes(StandardCharsets.UTF_8);
                exchange.getResponseHeaders().set("Content-Type","application/json");
                exchange.sendResponseHeaders(reply.status(),bytes.length);
                exchange.getResponseBody().write(bytes);
            }
        });
        server.start();
        props.add("routeroad.planning.base-url", () -> "http://localhost:" + server.getAddress().getPort());
    }

    @Autowired JdbcTemplate jdbc;
    @Autowired DataSource source;
    @Autowired BusinessCommandService commands;
    @Autowired CommandStore store;
    @Autowired CommandDocuments documents;
    @Autowired ScenarioBootstrapService bootstrap;
    @Autowired ScenarioMutationGuard guard;
    @Autowired ScenarioWriter writer;
    @Autowired ScenarioClockQuery clocks;
    @Autowired ScenarioClockService clockChanges;
    @Autowired PlatformTransactionManager transactions;
    @Autowired AccountService accounts;
    @MockitoSpyBean BusinessEventWriter events;
    @LocalServerPort int port;
    private HttpClient browser;
    private UUID generation, dispatcher;
    private String csrf;
    private final String password = UUID.randomUUID().toString();
    private GeneratedScenario input;

    @BeforeEach void setup() throws Exception {
        clean(); CALLS.clear();
        behavior = this::success;
        accounts.initializeDispatcher("planning-dispatcher",password,"Диспетчер");
        dispatcher = jdbc.queryForObject("select id from app_user where login='planning-dispatcher'",UUID.class);
        generation = bootstrap.initialize(DATE,NOW);
        input = GeneratedScenarioFixture.generate(new ScenarioGenerationRequest(DATE,42,
                ScenarioGeneratorConfig.effective(Map.of("n_orders",2,"n_couriers",1)).asMap()));
        transaction(() -> {
            writer.load(generation,input,NOW,Instant.now(),0,"greedy");
            var clock = clocks.get(null).orElseThrow().clock();
            events.append(BusinessEventType.DATA_LOADED,DATE,null,null,new Actor(dispatcher,"Диспетчер",Actor.Role.DISPATCHER),NOW,clock,"Загружено",Map.of());
        });
        browser = HttpClient.newBuilder().cookieHandler(new CookieManager(null,CookiePolicy.ACCEPT_ALL)).build();
        login("planning-dispatcher",password);
    }

    private void login(String login, String pass) throws Exception {
        var initial = send("GET","/api/me",null,Map.of(),401);
        var response = send("POST","/api/auth/login",JSON.writeValueAsString(Map.of("login",login,"password",pass)),
                Map.of("X-CSRF-Token",initial.headers().firstValue("X-CSRF-Token").orElseThrow()),200);
        csrf = JSON.readTree(response.body()).get("csrf_token").asString();
    }

    private void transaction(Runnable work) {
        new TransactionTemplate(transactions).executeWithoutResult(s -> {guard.lock();work.run();});
    }

    @AfterEach void cleanup() { if(browser!=null)browser.close(); clean(); }
    private void clean() {
        assertThat(jdbc.queryForObject("select current_schema()",String.class)).isEqualTo(SCHEMA);
        for (String table : List.of("alert_order","alert","business_event","api_command","assignment","route_stop","route","planning_run","service_order","app_user","courier","office","scenario_state")) {
            jdbc.update("delete from " + table);
        }
    }
    @AfterAll void stop() throws Exception {
        server.stop(0); serverThreads.shutdownNow();
        try(var connection=source.getConnection();var statement=connection.createStatement()) {
            connection.setSchema("public");statement.execute("drop schema " + SCHEMA + " cascade");
        }
    }

    private HttpResponse<String> send(String method,String path,String body,Map<String,String> headers,int expected) throws Exception {
        var request=HttpRequest.newBuilder(URI.create("http://localhost:"+port+path)).timeout(Duration.ofSeconds(8))
                .header("Origin","http://localhost:"+port);
        if(body!=null)request.header("Content-Type","application/json");
        headers.forEach(request::header);
        var response=browser.send(request.method(method,body==null?HttpRequest.BodyPublishers.noBody():HttpRequest.BodyPublishers.ofString(body)).build(),HttpResponse.BodyHandlers.ofString());
        assertThat(response.statusCode()).as(method+" "+path+" "+response.body()).isEqualTo(expected);
        assertThat(response.body()).doesNotContain(password,"private traceback","lease_until","request_hash",SECRET);
        return response;
    }

    private UUID start(UUID key,String algorithm,int expected) throws Exception {
        var body=new LinkedHashMap<String,Object>();body.put("date",DATE.toString());if(algorithm!=null)body.put("algorithm",algorithm);
        var response=send("POST","/api/planning-jobs",JSON.writeValueAsString(body),
                Map.of("X-CSRF-Token",csrf,"X-Scenario-ID",generation.toString(),"Idempotency-Key",key.toString()),expected);
        return expected==202?UUID.fromString(JSON.readTree(response.body()).get("operation_id").asString()):null;
    }
    private JsonNode operation(UUID id) throws Exception {return JSON.readTree(send("GET","/api/operations/"+id,null,Map.of(),200).body());}
    private BusinessCommandService.Lease claim() {return commands.claim(Set.of(InitialPlanningOperation.TYPE)).orElseThrow();}
    private void execute() {commands.execute(claim());}
    private void eligible(UUID id) {jdbc.update("update api_command set request=request #- '{execution,next_attempt_at}' where id=?",id);}
    private long count(String table) {return jdbc.queryForObject("select count(*) from "+table,Long.class);}

    /** Контрактный тестовый writer соблюдает предполагаемый A06; production Python writer пока отсутствует. */
    private AssignResponse write(Call call, String fault) {
        return new TransactionTemplate(transactions).execute(s -> {
            var state=guard.lock().orElseThrow();
            if(!state.id().equals(call.scenario())) throw new IllegalStateException("Old generation fenced by test writer");
            var command=store.findPlanningRequest(call.request().requestId()).orElseThrow();
            var execution=documents.section(command.request(),"execution");
            if(command.status()!=ApiCommandStatus.RUNNING || !call.token().toString().equals(execution.get("token"))
                    || !Instant.now().isBefore(Instant.parse(execution.get("lease_until").toString()))) {
                throw new IllegalStateException("Old token fenced by test writer");
            }
            long version=jdbc.queryForObject("select nextval('planning_run_plan_version_seq')",Long.class);
            var assigned=input.orders().getFirst();
            int unassigned=fault.equals("all_unassigned")?2:1;
            var metrics=Map.of("total_distance_m",unassigned==2?0:100,"violated_windows",0,"unassigned_count",unassigned,"solve_time_ms",7);
            jdbc.update("insert into planning_run(plan_version,request_id,run_type,algorithm,plan_date,model_now,created_at,metrics) values (?,?,'ASSIGN',?,?,?,?,cast(? as jsonb))",
                    version,call.request().requestId(),call.request().algorithm().toUpperCase(Locale.ROOT),DATE,java.sql.Timestamp.from(call.request().now()),java.sql.Timestamp.from(call.request().now()),JSON.writeValueAsString(metrics));
            UUID route=UUID.randomUUID();var courier=input.couriers().getFirst();
            if(unassigned!=2) {
                jdbc.update("insert into route(id,courier_id,plan_date,plan_version,is_active,algorithm,total_distance_m,violated_windows,created_at) values (?,?,?,?,false,?,100,0,?)",
                        route,courier.id(),DATE,version,call.request().algorithm().toUpperCase(Locale.ROOT),java.sql.Timestamp.from(call.request().now()));
                jdbc.update("insert into route_stop values (?,1,'OFFICE',null,?,?,?,0,0)",route,input.offices().getFirst().id(),java.sql.Timestamp.from(courier.shiftStart()),java.sql.Timestamp.from(courier.shiftStart()));
                jdbc.update("insert into route_stop values (?,2,'ORDER',?,null,?,?,100,0)",route,assigned.id(),java.sql.Timestamp.from(assigned.windowFrom()),java.sql.Timestamp.from(assigned.windowFrom().plusSeconds(assigned.serviceDurationS())));
            }
            var sourceVersions=documents.object(documents.section(command.request(),"resolved").get("order_versions"));
            for(var order:input.orders()) {
                boolean isAssigned=unassigned!=2 && order.id().equals(assigned.id());
                jdbc.update("insert into assignment(order_id,courier_id,route_id,plan_version,source_order_version,reason_code,reason_text,decided_by,created_at) values (?,?,?,?,?,?,?,'SYSTEM',?)",
                        order.id(),isAssigned?courier.id():null,isAssigned?route:null,version,Long.parseLong(sourceVersions.get(order.id().toString()).toString()),
                        isAssigned?(call.request().algorithm().equals("ortools")?"OPTIMIZED":"NEAREST"):"NO_CAPACITY",isAssigned?"Назначено":"Нет свободной смены",java.sql.Timestamp.from(call.request().now()));
            }
            switch(fault) {
                case "missing_assignment" -> jdbc.update("delete from assignment where order_id=? and plan_version=?",input.orders().getLast().id(),version);
                case "wrong_source" -> jdbc.update("update assignment set source_order_version=999 where plan_version=?",version);
                case "wrong_algorithm" -> jdbc.update("update planning_run set algorithm=? where plan_version=?",call.request().algorithm().equals("greedy")?"ORTOOLS":"GREEDY",version);
                case "wrong_now" -> jdbc.update("update planning_run set model_now=model_now+interval '1 second' where plan_version=?",version);
                case "wrong_date" -> jdbc.update("update planning_run set plan_date=plan_date+1 where plan_version=?",version);
                case "wrong_request" -> jdbc.update("update planning_run set request_id=? where plan_version=?",UUID.randomUUID(),version);
                case "bad_sequence" -> jdbc.update("update route_stop set sequence=3 where route_id=? and sequence=2",route);
                case "missing_stop" -> jdbc.update("delete from route_stop where route_id=? and sequence=2",route);
                case "bad_eta" -> jdbc.update("update route_stop set departure_eta=arrival_eta where route_id=? and type='ORDER'",route);
                case "wrong_metrics" -> jdbc.update("update planning_run set metrics=jsonb_set(metrics,'{total_distance_m}','101') where plan_version=?",version);
                case "unavailable" -> jdbc.update("update courier set is_available=false where id=?",courier.id());
                case "day_refused" -> jdbc.update("insert into business_event(id,type,service_date,courier_id,occurred_at,created_at,reason,payload) values (?,'COURIER_REFUSED',?,?,?,?,'Отказ','{}')",UUID.randomUUID(),DATE,courier.id(),java.sql.Timestamp.from(NOW),java.sql.Timestamp.from(NOW));
                case "wrong_decider" -> jdbc.update("update assignment set decided_by='DISPATCHER' where plan_version=?",version);
                default -> {}
            }
            var items=input.orders().stream().filter(o->unassigned==2||!o.id().equals(assigned.id()))
                    .map(o->new AssignResponse.Unassigned(o.id(),"NO_CAPACITY","Нет свободной смены")).toList();
            return new AssignResponse(call.request().requestId(),Long.toString(version),unassigned==2?0:1,2,items,
                    new com.routeroad.planning.infrastructure.entity.PlanningMetrics(unassigned==2?0:100,0,unassigned,7));
        });
    }
    private Reply success(Call call) {return new Reply(200,JSON.writeValueAsString(write(call,"valid")));}

    @ParameterizedTest @ValueSource(strings={"greedy","ortools"})
    void activatesExactlyOnceAndAllExistingGetsAgree(String algorithm) throws Exception {
        UUID key=UUID.randomUUID(), id=start(key,algorithm,202);
        assertThat(start(key,algorithm,202)).isEqualTo(id);
        start(UUID.randomUUID(),algorithm,409);
        execute();
        var result=operation(id);
        assertThat(result.get("status").asString()).isEqualTo("succeeded");
        assertThat(result.get("result").get("plan_version").isString()).isTrue();
        assertThat(result.get("result").get("metrics").get("unassigned_count").asInt()).isEqualTo(1);
        assertThat(jdbc.queryForList("select status from service_order order by status",String.class)).containsExactly("ASSIGNED","UNASSIGNED");
        assertThat(jdbc.queryForList("select version from service_order",Long.class)).containsOnly(2L);
        assertThat(count("planning_run")).isEqualTo(1);assertThat(count("assignment")).isEqualTo(2);
        assertThat(jdbc.queryForObject("select count(*) from route where is_active",Long.class)).isEqualTo(1);
        assertThat(jdbc.queryForObject("select config->>'algorithm' from scenario_state",String.class)).isEqualTo(algorithm);
        var event=JSON.readTree(jdbc.queryForObject("select payload::text from business_event where type='PLAN_ACTIVATED'",String.class));
        assertThat(event.get("order_ids").size()).isEqualTo(2);assertThat(event.get("actor").get("id").asString()).isEqualTo(dispatcher.toString());
        assertThat(jdbc.queryForObject("select activation_seq from business_event where type='PLAN_ACTIVATED'",Long.class)).isPositive();
        var workday=JSON.readTree(send("GET","/api/workday",null,Map.of(),200).body());
        assertThat(workday.get("has_routes").asBoolean()).isTrue();
        assertThat(workday.get("counts").get("orders_assigned").asInt()).isEqualTo(1);
        var orders=JSON.readTree(send("GET","/api/orders?page_size=1",null,Map.of(),200).body());
        assertThat(orders.get("total").asInt()).isEqualTo(2);assertThat(orders.get("items").size()).isEqualTo(1);
        for(var order:input.orders()) send("GET","/api/orders/"+order.id(),null,Map.of(),200);
        var couriers=JSON.readTree(send("GET","/api/couriers",null,Map.of(),200).body());
        assertThat(couriers.get("items").get(0).get("total_orders").asInt()).isEqualTo(1);
        var schedule=JSON.readTree(send("GET","/api/couriers/"+input.couriers().getFirst().id()+"/schedule",null,Map.of(),200).body());
        assertThat(schedule.get("route").isNull()).isFalse();
        var map=JSON.readTree(send("GET","/api/workday/map",null,Map.of(),200).body());
        assertThat(map.get("routes").size()).isEqualTo(1);
        send("GET","/api/alerts",null,Map.of(),200);send("GET","/api/history",null,Map.of(),200);send("GET","/api/health",null,Map.of(),200);
        assertThat(start(key,algorithm,202)).isEqualTo(id);
        assertThat(CALLS).hasSize(1);
        System.out.println("Planning contract test request: " + JSON.writeValueAsString(CALLS.getFirst().request()));
        System.out.println("Planning contract test operation: " + result);
        var rejected=start(UUID.randomUUID(),algorithm,409);
        assertThat(rejected).isNull();
        assertThat(jdbc.queryForObject("select count(*) from business_event where type='PLAN_ACTIVATED'",Long.class)).isEqualTo(1);
    }

    @Test void allUnassignedIsSuccessfulAndBlocksSecondInitialPlanEvenWithoutRoutes() throws Exception {
        behavior=c->new Reply(200,JSON.writeValueAsString(write(c,"all_unassigned")));
        var id=start(UUID.randomUUID(),null,202);execute();
        assertThat(operation(id).get("status").asString()).isEqualTo("succeeded");
        assertThat(count("route")).isZero();
        assertThat(jdbc.queryForList("select status from service_order",String.class)).containsOnly("UNASSIGNED");
        var response=send("POST","/api/planning-jobs",JSON.writeValueAsString(Map.of("date",DATE)),Map.of("X-CSRF-Token",csrf,"X-Scenario-ID",generation.toString(),"Idempotency-Key",UUID.randomUUID().toString()),409);
        assertThat(response.body()).contains("PLAN_ALREADY_ACTIVE");
    }

    @ParameterizedTest @ValueSource(strings={"missing_assignment","wrong_algorithm","wrong_now","wrong_date","wrong_request","bad_sequence","missing_stop","bad_eta","wrong_metrics","unavailable","day_refused","wrong_decider"})
    void invalidStoredPlanCannotPartiallyActivate(String fault) throws Exception {
        behavior=c->new Reply(200,JSON.writeValueAsString(write(c,fault)));
        var id=start(UUID.randomUUID(),"greedy",202);execute();
        assertThat(operation(id).get("status").asString()).isEqualTo("failed");
        assertThat(operation(id).get("error").get("code").asString()).isEqualTo("INVALID_PLAN");
        assertNotActivated();
    }

    private void assertNotActivated() {
        assertThat(jdbc.queryForObject("select count(*) from route where is_active",Long.class)).isZero();
        assertThat(jdbc.queryForObject("select count(*) from business_event where type='PLAN_ACTIVATED'",Long.class)).isZero();
        assertThat(jdbc.queryForList("select status from service_order",String.class)).containsOnly("NEW");
        assertThat(jdbc.queryForList("select version from service_order",Long.class)).containsOnly(1L);
    }

    @Test void inactivePlanIsInvisibleUntilAtomicApplicationAndDuplicateCallbackIsHarmless() throws Exception {
        var id=start(UUID.randomUUID(),"greedy",202);var lease=claim();
        var reply=write(new Call(new InitialPlanningOperationRequest(documents).request(lease.command()),generation,lease.token()),"valid");
        assertNotActivated();
        assertThat(JSON.readTree(send("GET","/api/workday",null,Map.of(),200).body()).get("has_routes").asBoolean()).isFalse();
        var list=JSON.readTree(send("GET","/api/orders",null,Map.of(),200).body());
        for(var order:list.get("items")) assertThat(order.get("assignment").isNull()).isTrue();
        callback(reply.version(),lease.token(),204);callback(reply.version(),lease.token(),204);
        assertThat(operation(id).get("status").asString()).isEqualTo("succeeded");
        assertThat(commands.apply(lease,reply)).isFalse();
        callback(reply.version(),UUID.randomUUID(),409);
        assertThat(jdbc.queryForObject("select count(*) from business_event where type='PLAN_ACTIVATED'",Long.class)).isEqualTo(1);
        assertThat(jdbc.queryForList("select version from service_order",Long.class)).containsOnly(2L);
    }

    // Чтение сохранённого запроса без второго алгоритма сборки HTTP DTO.
    record InitialPlanningOperationRequest(CommandDocuments documents) {
        AssignRequest request(CommandRecord c) {return documents.convert(documents.section(c.request(),"resolved").get("calculation"),AssignRequest.class);}
    }
    private void callback(long version,UUID token,int status) throws Exception {
        send("POST","/plans/ready","{\"plan_version\":\""+version+"\"}",Map.of("Authorization","Bearer "+SECRET,"X-Scenario-ID",generation.toString(),"X-Execution-Token",token.toString()),status);
    }

    @Test void callbackRequiresServiceSecretNotDispatcherSessionAndValidBody() throws Exception {
        send("POST","/plans/ready","{}",Map.of("X-CSRF-Token",csrf),401);
        send("POST","/plans/ready","{\"plan_version\":1}",Map.of("Authorization","Bearer "+SECRET,"X-Scenario-ID",generation.toString(),"X-Execution-Token",UUID.randomUUID().toString()),400);
        callback(999999,UUID.randomUUID(),404);
    }

    @Test void technicalRetryKeepsRequestIdAndUsesAlreadyCommittedImmutablePlan() throws Exception {
        behavior=c->{write(c,"valid");return new Reply(503,"private traceback");};
        var id=start(UUID.randomUUID(),"greedy",202);execute();
        assertThat(store.find(id).orElseThrow().status()).isEqualTo(ApiCommandStatus.PENDING);
        var original=documents.section(store.find(id).orElseThrow().request(),"resolved");
        eligible(id);execute();
        assertThat(operation(id).get("status").asString()).isEqualTo("succeeded");
        assertThat(CALLS).hasSize(1);assertThat(count("planning_run")).isEqualTo(1);
        assertThat(documents.section(store.find(id).orElseThrow().request(),"resolved")).isEqualTo(original);
    }

    @Test void networkRetriesAreBoundedAndPreserveAllCalculationParameters() throws Exception {
        behavior=c->new Reply(500,"private traceback");var id=start(UUID.randomUUID(),"ortools",202);
        execute();eligible(id);execute();eligible(id);execute();
        assertThat(operation(id).get("error").get("code").asString()).isEqualTo("TEMPORARY_UNAVAILABLE");
        assertThat(CALLS).hasSize(3);assertThat(CALLS.stream().map(Call::request).distinct().count()).isEqualTo(1);
        assertNotActivated();
    }

    @Test void changedOrderVersionSchedulesNewCalculationButDoesNotActivatePartOfOldPlan() throws Exception {
        var count=new AtomicInteger();
        behavior=c->{var response=write(c,"valid");if(count.incrementAndGet()==1)jdbc.update("update service_order set version=version+1 where id=?",input.orders().getFirst().id());return new Reply(200,JSON.writeValueAsString(response));};
        var id=start(UUID.randomUUID(),"greedy",202);execute();
        assertThat(store.find(id).orElseThrow().status()).isEqualTo(ApiCommandStatus.PENDING);
        assertThat(jdbc.queryForObject("select count(*) from route where is_active",Long.class)).isZero();
        eligible(id);execute();
        assertThat(operation(id).get("status").asString()).isEqualTo("succeeded");
        assertThat(CALLS.getFirst().request().requestId()).isNotEqualTo(CALLS.getLast().request().requestId());
        assertThat(count("planning_run")).isEqualTo(2);
        assertThat(jdbc.queryForObject("select count(*) from business_event where type='PLAN_ACTIVATED'",Long.class)).isEqualTo(1);
    }

    @Test void permanentlyStaleSourceVersionEventuallyFails() throws Exception {
        behavior=c->new Reply(200,JSON.writeValueAsString(write(c,"wrong_source")));
        var id=start(UUID.randomUUID(),"greedy",202);execute();eligible(id);execute();eligible(id);execute();
        assertThat(operation(id).get("error").get("code").asString()).isEqualTo("VERSION_CONFLICT");
        assertNotActivated();
    }

    @Test void sqlFailureAfterEventRollsBackStatusesRoutesRevisionAndActivation() throws Exception {
        doAnswer(call->{var result=call.callRealMethod();if(call.getArgument(0)==BusinessEventType.PLAN_ACTIVATED)throw new IllegalStateException("private traceback");return result;})
                .when((BusinessEventWriter) org.springframework.test.util.AopTestUtils.getUltimateTargetObject(events)).append(any(),any(),any(),any(),any(),any(),any(),any(),any());
        long revision=jdbc.queryForObject("select revision from scenario_state",Long.class);
        var id=start(UUID.randomUUID(),"ortools",202);execute();
        assertThat(operation(id).get("error").get("code").asString()).isEqualTo("INTERNAL_ERROR");
        assertNotActivated();
        assertThat(jdbc.queryForObject("select revision from scenario_state",Long.class)).isEqualTo(revision);
        assertThat(jdbc.queryForObject("select config->>'algorithm' from scenario_state",String.class)).isEqualTo("greedy");
    }

    @Test void resetDuringCalculationFencesLateWriterAndReusedObjectIds() throws Exception {
        var entered=new CountDownLatch(1);var release=new CountDownLatch(1);
        behavior=c->{entered.countDown();await(release);try{return success(c);}catch(IllegalStateException stale){return new Reply(409,"old generation");}};
        var id=start(UUID.randomUUID(),"greedy",202);var old=claim();
        try(var pool=Executors.newVirtualThreadPerTaskExecutor()) {
            var pending=pool.submit(()->commands.execute(old));
            try {
                assertThat(entered.await(3,TimeUnit.SECONDS)).isTrue();
                var accepted=send("POST","/api/demo/reset",null,Map.of("X-CSRF-Token",csrf,"X-Scenario-ID",generation.toString(),"Idempotency-Key",UUID.randomUUID().toString()),202);
                var reset=UUID.fromString(JSON.readTree(accepted.body()).get("operation_id").asString());
                commands.execute(commands.claim(Set.of("SCENARIO_RESET")).orElseThrow());
                generation=UUID.fromString(operation(reset).get("result").get("scenario_id").asString());
                transaction(()->writer.load(generation,input,NOW,Instant.now(),0,"greedy"));
            } finally {release.countDown();}
            pending.get(5,TimeUnit.SECONDS);
        }
        assertThat(operation(id).get("error").get("code").asString()).isEqualTo("SCENARIO_RESET");
        assertThat(count("planning_run")).isZero();assertNotActivated();
        assertThat(commands.apply(old,null)).isFalse();
    }

    @Test void expiredTokenCannotWriteOrActivateAndRecoveredCommandKeepsRequestId() throws Exception {
        var id=start(UUID.randomUUID(),"greedy",202);var old=claim();
        var request=new InitialPlanningOperationRequest(documents).request(old.command());
        jdbc.update("update api_command set request=jsonb_set(request,'{execution,lease_until}',to_jsonb('2000-01-01T00:00:00Z'::text)) where id=?",id);
        var fresh=claim();
        assertThat(fresh.token()).isNotEqualTo(old.token());
        assertThatThrownBy(()->write(new Call(request,generation,old.token()),"valid")).isInstanceOf(IllegalStateException.class);
        assertThat(commands.apply(old,null)).isFalse();
        commands.execute(fresh);
        assertThat(operation(id).get("status").asString()).isEqualTo("succeeded");
        assertThat(CALLS.getFirst().request().requestId()).isEqualTo(request.requestId());
    }

    @Test void concurrentSameKeyCreatesOneOperationAndDifferentContentsConflict() throws Exception {
        UUID key=UUID.randomUUID();
        var logical=new LogicalCommand(InitialPlanningOperation.TYPE,generation,null,Map.of("date",DATE,"algorithm","greedy"));
        try(var pool=Executors.newVirtualThreadPerTaskExecutor()) {
            var a=pool.submit(()->commands.accept(dispatcher,key,logical));var b=pool.submit(()->commands.accept(dispatcher,key,logical));
            assertThat(a.get().operationId()).isEqualTo(b.get().operationId());
        }
        assertThat(count("api_command")).isEqualTo(1);
        start(key,"ortools",409);
    }

    @Test void publicAuthorizationCsrfValidationAndScenarioChecks() throws Exception {
        send("POST","/api/planning-jobs",JSON.writeValueAsString(Map.of("date",DATE)),Map.of(),403);
        for(String body:List.of("{}","{\"date\":\"not-date\"}","{\"date\":\"2099-11-09\",\"algorithm\":\"unknown\"}","{\"date\":\"2099-11-09\",\"extra\":true}")) {
            send("POST","/api/planning-jobs",body,Map.of("X-CSRF-Token",csrf,"X-Scenario-ID",generation.toString(),"Idempotency-Key",UUID.randomUUID().toString()),400);
        }
        var old=generation;generation=UUID.randomUUID();start(UUID.randomUUID(),"greedy",409);generation=old;
        accounts.register(generation,"planning-rep",password,"Представитель",input.couriers().getFirst().id());
        browser.close();browser=HttpClient.newBuilder().cookieHandler(new CookieManager(null,CookiePolicy.ACCEPT_ALL)).build();
        login("planning-rep",password);start(UUID.randomUUID(),"greedy",403);
        browser.close();browser=HttpClient.newBuilder().cookieHandler(new CookieManager(null,CookiePolicy.ACCEPT_ALL)).build();
        var anonymous=send("GET","/api/me",null,Map.of(),401);csrf=anonymous.headers().firstValue("X-CSRF-Token").orElseThrow();
        start(UUID.randomUUID(),"greedy",401);
    }

    private static void await(CountDownLatch latch) {
        try {if(!latch.await(5,TimeUnit.SECONDS))throw new AssertionError("Timeout");}
        catch(InterruptedException e){Thread.currentThread().interrupt();throw new IllegalStateException(e);}
    }

    @Test void pythonStyleCallbackBeforeHttpResponseUsesSingleActivation() throws Exception {
        behavior = call -> {
            var response = write(call,"valid");
            try {callback(response.version(),call.token(),204);}
            catch(Exception e) {throw new IllegalStateException(e);}
            return new Reply(200,JSON.writeValueAsString(response));
        };
        var id=start(UUID.randomUUID(),"greedy",202);execute();
        assertThat(operation(id).get("status").asString()).isEqualTo("succeeded");
        assertThat(jdbc.queryForObject("select count(*) from business_event where type='PLAN_ACTIVATED'",Long.class)).isEqualTo(1);
        assertThat(jdbc.queryForList("select version from service_order",Long.class)).containsOnly(2L);
    }

    @ParameterizedTest @ValueSource(strings={"missing_run","wrong_version","wrong_response_request","wrong_counts","wrong_unassigned"})
    void rejectsInvalidHttpSummary(String fault) throws Exception {
        behavior = call -> {
            var response=write(call,"valid");
            var body=(tools.jackson.databind.node.ObjectNode) JSON.valueToTree(response);
            switch(fault) {
                case "missing_run" -> {transaction(()->{jdbc.update("delete from assignment");jdbc.update("delete from route_stop");jdbc.update("delete from route");jdbc.update("delete from planning_run");});}
                case "wrong_version" -> body.put("plan_version","9223372036854775807");
                case "wrong_response_request" -> body.put("request_id",UUID.randomUUID().toString());
                case "wrong_counts" -> body.put("routes_written",2);
                case "wrong_unassigned" -> body.putArray("unassigned");
                default -> throw new AssertionError();
            }
            return new Reply(200,body.toString());
        };
        var id=start(UUID.randomUUID(),"greedy",202);execute();
        assertThat(operation(id).get("error").get("code").asString()).isEqualTo("INVALID_PLAN");
        assertNotActivated();
    }

    @Test void optimisticLockingAndPublicVersionsRemainExactBeyondJavascriptPrecision() throws Exception {
        jdbc.update("update service_order set version=9007199254740993");
        jdbc.queryForObject("select setval('planning_run_plan_version_seq',9007199254740993,false)",Long.class);
        var id=start(UUID.randomUUID(),"ortools",202);execute();
        assertThat(operation(id).get("result").get("plan_version").asString()).isEqualTo("9007199254740993");
        var list=JSON.readTree(send("GET","/api/orders",null,Map.of(),200).body());
        for(var order:list.get("items")) {
            assertThat(order.get("version").asString()).isEqualTo("9007199254740994");
            assertThat(order.get("assignment").get("source_order_version").asString()).isEqualTo("9007199254740993");
            assertThat(order.get("assignment").get("plan_version").asString()).isEqualTo("9007199254740993");
        }
    }

    @Test void publicCommandRefusesProtectedStatusAndWrongDay() throws Exception {
        send("POST","/api/planning-jobs","{\"date\":\"2099-11-10\"}",Map.of("X-CSRF-Token",csrf,"X-Scenario-ID",generation.toString(),"Idempotency-Key",UUID.randomUUID().toString()),400);
        jdbc.update("update service_order set status='IN_PROGRESS' where id=?",input.orders().getFirst().id());
        start(UUID.randomUUID(),"greedy",409);
        assertThat(count("api_command")).isZero();
        assertThat(CALLS).isEmpty();
    }

    private JsonNode post(String path, Map<String, ?> body, UUID key, int expected) throws Exception {
        return JSON.readTree(send("POST", "/api/" + path, JSON.writeValueAsString(body), Map.of(
                "X-CSRF-Token",csrf, "X-Scenario-ID",generation.toString(),
                "Idempotency-Key",key.toString()), expected).body());
    }

    private void switchLogin(String name) throws Exception {
        browser.close();
        browser = HttpClient.newBuilder().cookieHandler(new CookieManager(null,CookiePolicy.ACCEPT_ALL)).build();
        login(name,password);
    }

    private String prepareMeeting() throws Exception {
        start(UUID.randomUUID(),"greedy",202);
        execute();
        var courier = input.couriers().getFirst().id();
        accounts.register(generation,"test-rep",password,"Представитель",courier);
        switchLogin("test-rep");
        return "orders/"+input.orders().getFirst().id()+"/";
    }

    @Test void executesMeetingOnceAndAllowsCompletionAfterDayRefusal() throws Exception {
        String path = prepareMeeting();
        var invalid = Map.of("occurred_at",NOW,"status","ARRIVED","base_version","2");
        assertThat(post(path+"status",invalid,UUID.randomUUID(),409).at("/error/code").asString())
                .isEqualTo("INVALID_STATUS_TRANSITION");
        int version = 2;
        for (String status : List.of("EN_ROUTE","ARRIVED","IN_PROGRESS","COMPLETED")) {
            if (status.equals("COMPLETED")) {
                var refusal=post("couriers/"+input.couriers().getFirst().id()+"/refusal",
                        Map.of("date",DATE,"occurred_at",NOW,"reason","Конец смены"),UUID.randomUUID(),200);
                assertThat(refusal.get("alert").isNull()).isTrue();
                assertThat(refusal.get("affected_order_ids").size()).isZero();
                assertThat(refusal.at("/courier/is_available").asBoolean()).isFalse();
            }
            UUID key=UUID.randomUUID();
            var body=Map.of("occurred_at",NOW,"status",status,"base_version",String.valueOf(version));
            var response=post(path+"status",body,key,200);
            assertThat(response.get("result").asString()).isEqualTo("APPLIED");
            assertThat(response.at("/order/version").asString()).isEqualTo(String.valueOf(++version));
            assertThat(post(path+"status",body,key,200).get("result").asString()).isEqualTo("DUPLICATE");
            assertThat(post(path+"status",body,UUID.randomUUID(),409).at("/error/code").asString()).isEqualTo("VERSION_CONFLICT");
        }
        assertThat(jdbc.queryForObject("select count(*) from business_event where type='STATUS_CHANGED'",Integer.class)).isEqualTo(4);
    }

    /** Имитирует запись расчётчика в общую БД до ответа на /reassign. */
    private Reply partialPlan(ReassignmentClient.Request request, UUID target, boolean delayed) {
        return new TransactionTemplate(transactions).execute(tx -> {
            guard.lock();
            var item = input.orders().getFirst();
            var courier = input.couriers().getFirst();
            var now = java.sql.Timestamp.from(request.now());
            long version = jdbc.queryForObject("select nextval('planning_run_plan_version_seq')",Long.class);
            var metrics = new com.routeroad.planning.infrastructure.entity.PlanningMetrics(100,delayed?1:0,0,3);
            jdbc.update("""
                insert into planning_run(plan_version,request_id,run_type,event_type,algorithm,plan_date,model_now,created_at,metrics)
                values (?,?,'REASSIGN',?,'GREEDY',?,?,?,cast(? as jsonb))
                """,version,request.requestId(),request.event().type().name(),DATE,now,now,JSON.writeValueAsString(metrics));
            var route=UUID.randomUUID();
            jdbc.update("""
                insert into route(id,courier_id,plan_date,plan_version,is_active,algorithm,total_distance_m,violated_windows,created_at)
                values (?,?,?,?,false,'GREEDY',100,?,?)
                """,route,target,DATE,version,delayed?1:0,now);
            var departure=java.sql.Timestamp.from(courier.shiftStart());
            jdbc.update("insert into route_stop values (?,1,'OFFICE',null,?,?,?,0,0)",route,courier.officeId(),departure,departure);
            var start=delayed?item.windowTo().plusSeconds(600):item.windowFrom();
            jdbc.update("insert into route_stop values (?,2,'ORDER',?,null,?,?,100,?)",route,item.id(),
                    java.sql.Timestamp.from(start),java.sql.Timestamp.from(start.plusSeconds(item.serviceDurationS())),delayed?600:0);
            jdbc.update("""
                insert into assignment(order_id,courier_id,route_id,plan_version,source_order_version,reason_code,reason_text,decided_by,created_at)
                values (?,?,?,?,?,?,'Проверка',?,?)
                """,item.id(),target,route,version,delayed?2:3,delayed?"NEAREST":"MANUAL_DISPATCHER",delayed?"SYSTEM":"DISPATCHER",now);
            return new Reply(200,JSON.writeValueAsString(new ReassignmentClient.Response(request.requestId(),Long.toString(version),
                    delayed?List.of(target):List.of(courier.id(),target),1,List.of(),metrics)));
        });
    }

    @ParameterizedTest @ValueSource(strings={"success","stale","error"})
    void manualTransferOnlyClosesAlertAfterActivation(String mode) throws Exception {
        String path=prepareMeeting();
        var refusal=post(path+"refusal",Map.of("reason","Нет возможности","occurred_at",NOW,"base_version","2"),UUID.randomUUID(),200);
        var target=UUID.randomUUID();
        jdbc.update("""
            insert into courier(id,name,office_id,shift_start,shift_end,is_available)
            select ?,'Новый исполнитель',office_id,shift_start,shift_end,true from courier
            """,target);
        switchLogin("planning-dispatcher");
        var body=Map.of("base_version","3","target_courier_id",target,"alert_id",refusal.at("/alert/id").asString());
        var operationId=UUID.fromString(post(path+"reassignment",body,UUID.randomUUID(),202).get("operation_id").asString());
        recalculation=request -> {
            if(mode.equals("error")) return new Reply(400,"{}");
            var reply=partialPlan(request,target,false);
            if(mode.equals("stale")) jdbc.update("update service_order set version=version+1 where id=?",input.orders().getFirst().id());
            return reply;
        };
        commands.execute(commands.claim(Set.of("MANUAL_REASSIGN")).orElseThrow());
        var outcome=operation(operationId);
        boolean success=mode.equals("success");
        assertThat(outcome.get("status").asString()).as(outcome.toString()).isEqualTo(success?"succeeded":"failed");
        assertThat(jdbc.queryForObject("select status from alert",String.class)).isEqualTo(success?"RESOLVED":"OPEN");
        assertThat(jdbc.queryForObject("select courier_id from route where is_active",UUID.class))
                .isEqualTo(success?target:input.couriers().getFirst().id());
        send("GET","/api/workday/map",null,Map.of(),200);
        send("GET","/api/couriers/"+target+"/schedule",null,Map.of(),200);
        switchLogin("test-rep");
        send("GET","/api/orders/"+input.orders().getFirst().id(),null,Map.of(),success?403:200);
    }

    @Test void delayActivatesPlanAndReportsWindowViolation() throws Exception {
        String path=prepareMeeting();
        recalculation=request -> partialPlan(request,input.couriers().getFirst().id(),true);
        var accepted=post(path+"delay", Map.of("base_version","2","delay_s",7800,"occurred_at",NOW), UUID.randomUUID(),202);
        commands.execute(commands.claim(Set.of("COURIER_DELAYED")).orElseThrow());
        var outcome=operation(UUID.fromString(accepted.get("operation_id").asString()));
        assertThat(outcome.at("/result/eta_recalculated").asBoolean()).as(outcome.toString()).isTrue();
        assertThat(outcome.at("/result/alert_id").asString()).isEqualTo(jdbc.queryForObject("select id::text from alert",String.class));
    }

    @Test void positionIsOwnedMonotonicAndVisibleInExistingGets() throws Exception {
        prepareMeeting();
        UUID courier=input.couriers().getFirst().id();
        var headers=new HashMap<>(Map.of("X-CSRF-Token",csrf,"X-Scenario-ID",generation.toString(),
                "Idempotency-Key",UUID.randomUUID().toString()));
        var path="/api/couriers/"+courier+"/position";
        var body=JSON.writeValueAsString(Map.of("lat",55.1,"lon",82.9,"at",NOW));
        send("POST",path,body,headers,204);
        send("POST",path,body,headers,204);
        headers.put("Idempotency-Key",UUID.randomUUID().toString());
        send("POST",path,JSON.writeValueAsString(Map.of("lat",54.0,"lon",81.0,"at",NOW.minusSeconds(1))),headers,204);
        var schedule=JSON.readTree(send("GET","/api/couriers/"+courier+"/schedule",null,Map.of(),200).body());
        assertThat(schedule.at("/courier/position/lat").asDouble()).isEqualTo(55.1);
        assertThat(schedule.at("/courier/position/at").asString()).isEqualTo(NOW.toString());
        headers.put("Idempotency-Key",UUID.randomUUID().toString());
        send("POST","/api/couriers/"+UUID.randomUUID()+"/position",body,headers,403);
        send("POST",path,JSON.writeValueAsString(Map.of("lat",91,"lon",82,"at",NOW)),headers,400);
        send("POST",path,JSON.writeValueAsString(Map.of("lat",55,"lon",82,"at",NOW.plusSeconds(5))),headers,409);
        var badGeneration=new HashMap<>(headers); badGeneration.put("X-Scenario-ID",UUID.randomUUID().toString());
        send("POST",path,body,badGeneration,409);
        send("POST",path,body,Map.of("X-Scenario-ID",generation.toString(),"Idempotency-Key",UUID.randomUUID().toString()),403);
        switchLogin("planning-dispatcher");
        var list=JSON.readTree(send("GET","/api/couriers",null,Map.of(),200).body());
        assertThat(list.at("/items/0/position/lat").asDouble()).isEqualTo(55.1);
        var map=JSON.readTree(send("GET","/api/workday/map",null,Map.of(),200).body());
        assertThat(map.at("/couriers/0/position/lon").asDouble()).isEqualTo(82.9);
        headers.put("X-CSRF-Token",csrf);
        send("POST",path,body,headers,403);
        browser.close(); browser=HttpClient.newBuilder().cookieHandler(new CookieManager(null,CookiePolicy.ACCEPT_ALL)).build();
        var anonymous=send("GET","/api/me",null,Map.of(),401);
        headers.put("X-CSRF-Token",anonymous.headers().firstValue("X-CSRF-Token").orElseThrow());
        send("POST",path,body,headers,401);
    }

    @Test void directStatusKeepsPredecessorInIdempotencyAndDoesNotMaskOtherChanges() throws Exception {
        var path=prepareMeeting()+"status";
        UUID previous=UUID.randomUUID(), next=UUID.randomUUID();
        post(path,Map.of("status","EN_ROUTE","occurred_at",NOW,"base_version","2"),previous,200);
        var linked=Map.of("status","ARRIVED","occurred_at",NOW,"base_version","2","previous_action_id",previous);
        assertThat(post(path,linked,next,200).at("/order/version").asString()).isEqualTo("4");
        assertThat(post(path,linked,next,200).get("result").asString()).isEqualTo("DUPLICATE");
        var modified=new HashMap<String,Object>(linked);modified.put("previous_action_id",UUID.randomUUID());
        assertThat(post(path,modified,next,409).at("/error/code").asString()).isEqualTo("IDEMPOTENCY_KEY_REUSED");
        assertThat(post(path,modified,UUID.randomUUID(),409).at("/error/code").asString()).isEqualTo("OFFLINE_CHAIN_INVALID");
        jdbc.update("update service_order set version=version+1 where id=?",input.orders().getFirst().id());
        assertThat(post(path,Map.of("status","IN_PROGRESS","occurred_at",NOW,"base_version","2","previous_action_id",next),UUID.randomUUID(),409)
                .at("/error/code").asString()).isEqualTo("VERSION_CONFLICT");
    }

    @Test void individualRefusalKeepsOwnershipButBlocksActionsAndIsIdempotent() throws Exception {
        String path=prepareMeeting();
        UUID key=UUID.randomUUID();
        var body=Map.of("reason","Невозможно приехать","occurred_at",NOW,"base_version","2");
        var response=post(path+"refusal",body,key,200);
        var replay=post(path+"refusal",body,key,200);
        assertThat(replay).isEqualTo(response);
        assertThat(count("alert")).isEqualTo(1);
        assertThat(count("alert_order")).isEqualTo(1);
        var card=JSON.readTree(send("GET","/api/"+path.substring(0,path.length()-1),null,Map.of(),200).body());
        assertThat(card.at("/order/available_actions").size()).isZero();
        assertThat(card.at("/order/assignment/courier_id").asString()).isEqualTo(input.couriers().getFirst().id().toString());
        assertThat(post(path+"status",Map.of("status","EN_ROUTE","occurred_at",NOW,"base_version","3"),UUID.randomUUID(),409)
                .at("/error/code").asString()).isEqualTo("REFUSAL_ALREADY_ACCEPTED");
        assertThat(jdbc.queryForObject("select deadline_at-created_at=interval '10 minutes' from alert",Boolean.class)).isTrue();
    }

    @Test void eventFailureRollsBackStatusVersionAndCommandReceipt() throws Exception {
        String path=prepareMeeting();
        long before=count("api_command");
        doThrow(new com.routeroad.shared.application.exception.CommandException(409,"CONFLICT","Тестовый отказ записи события"))
                .when(org.springframework.test.util.AopTestUtils.<BusinessEventWriter>getUltimateTargetObject(events)).append(eq(BusinessEventType.STATUS_CHANGED),any(),any(),any(),any(),any(),any(),any(),any());
        post(path+"status",Map.of("status","EN_ROUTE","occurred_at",NOW,"base_version","2"),UUID.randomUUID(),409);
        assertThat(jdbc.queryForObject("select version from service_order where id=?",Long.class,input.orders().getFirst().id())).isEqualTo(2);
        assertThat(jdbc.queryForObject("select status from service_order where id=?",String.class,input.orders().getFirst().id())).isEqualTo("ASSIGNED");
        assertThat(count("api_command")).isEqualTo(before);
        assertThat(jdbc.queryForObject("select count(*) from business_event where type='STATUS_CHANGED'",Integer.class)).isZero();
    }

    @Test void clockSpeedUsesPersistedAnchorsAndRequiresCurrentDispatcher() throws Exception {
        var original=clocks.get(null).orElseThrow().clock();
        var running=clockChanges.changeSpeed(dispatcher,generation,2);
        assertThat(running.now()).isEqualTo(original.now());
        assertThat(running.revision()).isEqualTo(original.revision()+1);
        jdbc.update("update scenario_state set real_anchor_at=real_anchor_at-interval '5 seconds'");
        var paused=clockChanges.changeSpeed(dispatcher,generation,0);
        assertThat(paused.now()).isAfterOrEqualTo(NOW.plusSeconds(10));
        assertThat(clocks.get(null).orElseThrow().clock().now()).isEqualTo(paused.now());
        assertThat(clockChanges.changeSpeed(dispatcher,generation,0).revision()).isEqualTo(paused.revision());
        assertThatThrownBy(()->clockChanges.changeSpeed(dispatcher,UUID.randomUUID(),1))
                .isInstanceOf(com.routeroad.shared.application.exception.CommandException.class);
        assertThatThrownBy(()->clockChanges.changeSpeed(dispatcher,generation,Double.NaN))
                .isInstanceOf(com.routeroad.shared.application.exception.CommandException.class);
        var courier=input.couriers().getFirst().id();
        accounts.register(generation,"clock-representative",password,"Представитель",courier);
        UUID rep=jdbc.queryForObject("select id from app_user where login='clock-representative'",UUID.class);
        assertThatThrownBy(()->clockChanges.changeSpeed(rep,generation,1))
                .isInstanceOf(com.routeroad.shared.application.exception.CommandException.class);
        assertThat(jdbc.queryForObject("select speed from scenario_state",Double.class)).isZero();
    }

    @ParameterizedTest @ValueSource(strings={"[]","[[1,2]]","[[181,0],[1,2]]","[[1,91],[2,3]]","[[1],[2,3]]","[[1,2,3],[2,3]]","[[null,2],[2,3]]","[[\"1\",2],[2,3]]","[{},[1,2]]","{}"})
    void v6RejectsMalformedRoadCoordinates(String value) throws Exception {
        start(UUID.randomUUID(),"greedy",202); execute();
        assertThatThrownBy(()->jdbc.update("update route set road_coordinates=cast(? as jsonb)",value))
                .isInstanceOf(org.springframework.dao.DataAccessException.class);
        assertThat(jdbc.queryForObject("select count(*) from route where road_coordinates is not null",Integer.class)).isZero();
    }

    @Test void productionWorkerRunsSavedPendingPlanningCommand() throws Exception {
        var id=start(UUID.randomUUID(),"ortools",202);
        var worker=new com.routeroad.shared.infrastructure.worker.CommandWorker(commands);
        try {
            worker.tick();
            long deadline=System.nanoTime()+TimeUnit.SECONDS.toNanos(5);
            while(System.nanoTime()<deadline && store.find(id).orElseThrow().status()!=ApiCommandStatus.SUCCEEDED) {
                Thread.sleep(20);
            }
            assertThat(operation(id).get("status").asString()).isEqualTo("succeeded");
        } finally {worker.stop();}
    }
}
