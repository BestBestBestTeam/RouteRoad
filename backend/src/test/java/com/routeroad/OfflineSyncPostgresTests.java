package com.routeroad;

import com.routeroad.auth.application.service.AccountService;
import com.routeroad.execution.application.service.*;
import com.routeroad.execution.domain.BusinessEventType;
import com.routeroad.scenario.application.interfaces.*;
import com.routeroad.scenario.application.service.*;
import com.routeroad.shared.api.dto.Actor;
import com.routeroad.shared.application.service.BusinessCommandService;
import java.net.*;
import java.net.http.*;
import java.sql.Timestamp;
import java.time.*;
import java.util.*;
import java.util.concurrent.*;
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
import org.springframework.test.util.AopTestUtils;
import org.springframework.transaction.PlatformTransactionManager;
import org.springframework.transaction.support.TransactionTemplate;
import tools.jackson.databind.JsonNode;
import tools.jackson.databind.json.JsonMapper;
import static org.assertj.core.api.Assertions.*;
import static org.mockito.ArgumentMatchers.*;
import static org.mockito.Mockito.*;

/** Настоящие Tomcat и PostgreSQL; планы в setup являются контролируемыми тестовыми данными. */
@SpringBootTest(webEnvironment=SpringBootTest.WebEnvironment.RANDOM_PORT,properties={
        "routeroad.demo.enabled=true","routeroad.demo.workday-start=08:00",
        "routeroad.planning.enabled=false","routeroad.reassignment.enabled=false"})
@ActiveProfiles("local")
@EnabledIfEnvironmentVariable(named="ROUTEROAD_REPOSITORY_TESTS",matches="true")
@TestInstance(TestInstance.Lifecycle.PER_CLASS)
@DirtiesContext(classMode=DirtiesContext.ClassMode.AFTER_CLASS)
class OfflineSyncPostgresTests {
    private static final String SCHEMA="sync_test_"+UUID.randomUUID().toString().replace("-","");
    private static final LocalDate DATE=LocalDate.of(2099,11,9);
    private static final Instant NOW=Instant.parse("2099-11-09T05:00:00Z"), AT=NOW.minusSeconds(3600);
    private static final JsonMapper JSON=JsonMapper.builder().build();
    private final String password=UUID.randomUUID().toString();
    @DynamicPropertySource static void database(DynamicPropertyRegistry props) {
        String url=System.getenv("DB_URL");
        props.add("spring.datasource.url",()->url+(url.contains("?")?"&":"?")+"currentSchema="+SCHEMA);
        props.add("spring.flyway.default-schema",()->SCHEMA);
    }
    @Autowired JdbcTemplate db;
    @Autowired DataSource source;
    @Autowired PlatformTransactionManager transactions;
    @Autowired ScenarioMutationGuard guard;
    @Autowired ScenarioBootstrapService bootstrap;
    @Autowired ScenarioWriter writer;
    @Autowired ScenarioClockQuery clocks;
    @Autowired AccountService accounts;
    @Autowired BusinessCommandService commands;
    @MockitoSpyBean BusinessEventWriter events;
    @MockitoSpyBean StatusCommandService statuses;
    @LocalServerPort int port;
    GeneratedScenario input;
    UUID generation,dispatcher,representative;
    Browser rep,admin;
    final List<Browser> browsers=new ArrayList<>();

    @BeforeEach void setup() throws Exception {
        clean();accounts.initializeDispatcher("sync-dispatcher",password,"Диспетчер");
        dispatcher=db.queryForObject("select id from app_user where login='sync-dispatcher'",UUID.class);
        generation=bootstrap.initialize(DATE,NOW);
        input=GeneratedScenarioFixture.generate(new ScenarioGenerationRequest(DATE,31,
                ScenarioGeneratorConfig.effective(Map.of("n_orders",4,"n_couriers",2,"point_source","random")).asMap()));
        tx(()->{
            writer.load(generation,input,NOW,Instant.now(),0,"greedy");
            var clock=clocks.get(null).orElseThrow().clock();
            var actor=new Actor(dispatcher,"Диспетчер",Actor.Role.DISPATCHER);
            events.append(BusinessEventType.DATA_LOADED,DATE,null,null,actor,NOW,clock,"Тестовый сценарий",Map.of());
            long plan=db.queryForObject("select nextval('planning_run_plan_version_seq')",Long.class);
            db.update("insert into planning_run(plan_version,request_id,run_type,algorithm,plan_date,model_now,created_at,metrics) values (?,?,'ASSIGN','GREEDY',?,?,?,'{\"total_distance_m\":400,\"violated_windows\":0,\"unassigned_count\":0,\"solve_time_ms\":1}')",
                    plan,UUID.randomUUID(),DATE,Timestamp.from(NOW),Timestamp.from(NOW));
            for(int c=0;c<2;c++){
                var route=UUID.randomUUID();var courier=input.couriers().get(c).id();
                db.update("insert into route(id,courier_id,plan_date,plan_version,is_active,algorithm,total_distance_m,violated_windows,created_at) values (?,?,?,?,true,'GREEDY',200,0,?)",route,courier,DATE,plan,Timestamp.from(NOW));
                db.update("insert into route_stop values (?,1,'OFFICE',null,?,?,?,0,0)",route,input.offices().getFirst().id(),Timestamp.from(AT),Timestamp.from(AT));
                for(int n=0;n<2;n++){
                    var order=input.orders().get(c*2+n);
                    db.update("insert into route_stop values (?,?,'ORDER',?,null,?,?,100,0)",route,n+2,order.id(),Timestamp.from(AT.plusSeconds(n*600)),Timestamp.from(AT.plusSeconds((n+1)*600)));
                    db.update("insert into assignment values (?,?,?,?,1,'NEAREST','Тестовое назначение','SYSTEM',?)",order.id(),courier,route,plan,Timestamp.from(NOW));
                }
            }
            db.update("update service_order set status='ASSIGNED',version=5");
            events.append(BusinessEventType.PLAN_ACTIVATED,DATE,null,null,actor,NOW,clock,"Тестовая активация",Map.of("plan_version",Long.toString(plan),"order_ids",input.orders().stream().map(GeneratedScenario.Order::id).toList()));
        });
        accounts.register(generation,"sync-a",password,"Представитель A",input.couriers().getFirst().id());
        accounts.register(generation,"sync-b",password,"Представитель B",input.couriers().getLast().id());
        representative=db.queryForObject("select id from app_user where login='sync-a'",UUID.class);
        rep=browser("sync-a");admin=browser("sync-dispatcher");
    }
    private void tx(Runnable work){new TransactionTemplate(transactions).executeWithoutResult(s->{guard.lock();work.run();});}
    private UUID order(){return input.orders().getFirst().id();}
    private long count(String table){return db.queryForObject("select count(*) from "+table,Long.class);}
    private long version(){return db.queryForObject("select version from service_order where id=?",Long.class,order());}
    private long conflicts(){return db.queryForObject("select count(*) from business_event where type='OFFLINE_ACTION_CONFLICT'",Long.class);}
    private void clean(){
        assertThat(db.queryForObject("select current_schema()",String.class)).isEqualTo(SCHEMA);
        for(String table:List.of("alert_order","alert","business_event","api_command","assignment","route_stop","route","planning_run","service_order","app_user","courier","office","scenario_state"))db.update("delete from "+table);
    }
    @AfterEach void cleanup(){browsers.forEach(b->b.client.close());browsers.clear();clean();}
    @AfterAll void drop() throws Exception {
        try(var c=source.getConnection();var s=c.createStatement()){
            c.setSchema("public");s.execute("drop schema "+SCHEMA+" cascade");
        }
    }
    private Browser browser(String login) throws Exception {var b=new Browser();browsers.add(b);b.login(login);return b;}
    class Browser {
        final HttpClient client=HttpClient.newBuilder().cookieHandler(new CookieManager(null,CookiePolicy.ACCEPT_ALL)).build();
        String csrf;
        JsonNode send(String method,String path,Object body,Map<String,String> headers,int expected) throws Exception {
            var request=HttpRequest.newBuilder(URI.create("http://localhost:"+port+path)).timeout(Duration.ofSeconds(15)).header("Origin","http://localhost:"+port);
            if(csrf!=null)request.header("X-CSRF-Token",csrf);
            if(body!=null)request.header("Content-Type","application/json");
            headers.forEach(request::header);
            var response=client.send(request.method(method,body==null?HttpRequest.BodyPublishers.noBody():HttpRequest.BodyPublishers.ofString(JSON.writeValueAsString(body))).build(),HttpResponse.BodyHandlers.ofString());
            assertThat(response.statusCode()).as(path+" "+response.body()).isEqualTo(expected);
            if(response.headers().firstValue("X-CSRF-Token").isPresent())csrf=response.headers().firstValue("X-CSRF-Token").orElseThrow();
            assertThat(response.body()).doesNotContain(password,"request_hash","password_hash");
            return response.body().isEmpty()?JSON.nullNode():JSON.readTree(response.body());
        }
        void login(String login) throws Exception {send("GET","/api/me",null,Map.of(),401);csrf=send("POST","/api/auth/login",Map.of("login",login,"password",password),Map.of(),200).get("csrf_token").asString();}
        JsonNode sync(List<Map<String,Object>> actions,int expected) throws Exception {return send("POST","/api/sync",Map.of("actions",actions),Map.of("X-Scenario-ID",generation.toString()),expected);}
        JsonNode online(Map<String,Object> action,int expected) throws Exception {
            var body=new LinkedHashMap<>(action);body.remove("client_action_id");body.remove("order_id");
            return send("POST","/api/orders/"+action.get("order_id")+"/status",body,Map.of("X-Scenario-ID",generation.toString(),"Idempotency-Key",action.get("client_action_id").toString()),expected);
        }
    }
    private Map<String,Object> action(UUID id,UUID order,String status,String version,UUID previous,int seconds){
        var a=new LinkedHashMap<String,Object>();a.put("client_action_id",id);a.put("order_id",order);a.put("status",status);a.put("base_version",version);a.put("previous_action_id",previous);a.put("occurred_at",AT.plusSeconds(seconds));return a;
    }
    private List<Map<String,Object>> chain(){
        var list=new ArrayList<Map<String,Object>>();UUID previous=null;int t=0;
        for(String status:List.of("EN_ROUTE","ARRIVED","IN_PROGRESS","COMPLETED")){
            var id=UUID.randomUUID();list.add(action(id,order(),status,"5",previous,t++*60));previous=id;
        }return list;
    }
    private void reasons(JsonNode response,String... expected){assertThat(response.get("results")).extracting(n->n.get("reason").isNull()?null:n.get("reason").asString()).containsExactly(expected);}

    @Test void completeChainIsDurableIdempotentAndVisibleInGets() throws Exception {
        var actions=chain();var first=rep.sync(actions,200);
        assertThat(first.get("results")).extracting(n->n.get("result").asString()).containsOnly("APPLIED");
        assertThat(version()).isEqualTo(9);assertThat(conflicts()).isZero();assertThat(count("alert")).isZero();
        var repeat=browser("sync-a").sync(actions,200);
        assertThat(repeat.get("results")).extracting(n->n.get("result").asString()).containsOnly("DUPLICATE");
        assertThat(version()).isEqualTo(9);
        assertThat(db.queryForObject("select count(*) from business_event where type='STATUS_CHANGED'",Integer.class)).isEqualTo(4);
        assertThat(rep.send("GET","/api/orders/"+order(),null,Map.of(),200).at("/order/status").asString()).isEqualTo("COMPLETED");
        assertThat(admin.send("GET","/api/workday",null,Map.of(),200).at("/counts/orders_completed").asInt()).isEqualTo(1);
        assertThat(first.at("/clock/revision").isString()).isTrue();
        System.out.println("Sync success HTTP: "+first);
    }
    @Test void dependenciesAreAppliedEvenWhenDeliveryArrayIsReversed() throws Exception {
        var actions=chain();Collections.reverse(actions);rep.sync(actions,200);assertThat(version()).isEqualTo(9);
    }
    @Test void lostOnlineResponseAndExplicitNullUseSameCommandIdentity() throws Exception {
        var action=chain().getFirst();var online=new LinkedHashMap<>(action);online.remove("previous_action_id");
        rep.online(online,200);var response=rep.sync(List.of(action),200);
        assertThat(response.at("/results/0/result").asString()).isEqualTo("DUPLICATE");assertThat(version()).isEqualTo(6);
        var changed=new LinkedHashMap<>(action);changed.put("reason","Другое содержание");
        rep.sync(List.of(changed),409);assertThat(version()).isEqualTo(6);
    }
    @Test void independentChangeRejectsChainAndPersistsOneAuditPerAction() throws Exception {
        db.update("update service_order set version=6 where id=?",order());var actions=chain();
        var response=rep.sync(actions,200);reasons(response,"VERSION_CONFLICT","DEPENDENCY_CONFLICT","DEPENDENCY_CONFLICT","DEPENDENCY_CONFLICT");
        rep.sync(actions,200);assertThat(conflicts()).isEqualTo(4);assertThat(version()).isEqualTo(6);
        assertThat(db.queryForObject("select count(*) from api_command where status='FAILED'",Integer.class)).isEqualTo(4);
        var history=admin.send("GET","/api/history?type=sync_conflict",null,Map.of(),200);
        assertThat(history.at("/total").asInt()).isEqualTo(4);
        assertThat(history.toString()).contains("VERSION_CONFLICT","sync_conflict");
        System.out.println("Sync conflict HTTP: "+response);System.out.println("Sync conflict history HTTP: "+history);
    }
    @Test void cancelledActionDoesNotRollBackAnIndependentOrder() throws Exception {
        db.update("update service_order set status='CANCELLED',version=6 where id=?",order());
        var a=chain().getFirst();var other=action(UUID.randomUUID(),input.orders().get(1).id(),"EN_ROUTE","5",null,1);
        reasons(rep.sync(List.of(a,other),200),"ORDER_CANCELLED",null);
        assertThat(db.queryForObject("select status from service_order where id=?",String.class,other.get("order_id"))).isEqualTo("EN_ROUTE");
    }
    @Test void unavailableForeignAndMissingOrdersNeverLeakCards() throws Exception {
        for(UUID id:List.of(input.orders().getLast().id(),UUID.randomUUID())){
            var response=rep.sync(List.of(action(UUID.randomUUID(),id,"EN_ROUTE","5",null,0)),200);
            reasons(response,"ORDER_UNAVAILABLE");assertThat(response.at("/results/0/order").isNull()).isTrue();
        }
        assertThat(conflicts()).isEqualTo(2);assertThat(db.queryForObject("select count(*) from business_event where type='OFFLINE_ACTION_CONFLICT' and order_id is not null",Integer.class)).isZero();
    }
    @Test void rescheduledOrderIsUnavailableInTheCurrentDay() throws Exception {
        db.update("update service_order set service_date=service_date+1,status='NEW',version=6 where id=?",order());
        var r=rep.sync(List.of(chain().getFirst()),200);reasons(r,"ORDER_UNAVAILABLE");assertThat(r.at("/results/0/order").isNull()).isTrue();
    }
    @Test void changedConfirmedAssignmentHidesNewCourierAndRetainsHistoricalReason() throws Exception {
        tx(()->{
            long plan=db.queryForObject("select nextval('planning_run_plan_version_seq')",Long.class);
            db.update("insert into planning_run(plan_version,request_id,run_type,event_type,algorithm,plan_date,model_now,created_at,metrics) values (?,?,'REASSIGN','MANUAL_REASSIGN','GREEDY',?,?,?,'{\"total_distance_m\":0,\"violated_windows\":0,\"unassigned_count\":0,\"solve_time_ms\":1}')",plan,UUID.randomUUID(),DATE,Timestamp.from(NOW),Timestamp.from(NOW));
            var target=input.couriers().getLast().id();var route=UUID.randomUUID();
            db.update("update route set is_active=false where courier_id=?",target);
            db.update("insert into route(id,courier_id,plan_date,plan_version,is_active,algorithm,total_distance_m,violated_windows,created_at) values (?,?,?,?,true,'GREEDY',100,0,?)",route,target,DATE,plan,Timestamp.from(NOW));
            db.update("insert into route_stop values (?,1,'OFFICE',null,?,?,?,0,0)",route,input.offices().getFirst().id(),Timestamp.from(AT),Timestamp.from(AT));
            db.update("insert into route_stop values (?,2,'ORDER',?,null,?,?,100,0)",route,order(),Timestamp.from(AT),Timestamp.from(AT.plusSeconds(600)));
            db.update("insert into assignment values (?,?,?,?,5,'MANUAL_DISPATCHER','Передано','DISPATCHER',?)",order(),target,route,plan,Timestamp.from(NOW));
            db.update("update service_order set version=6 where id=?",order());
            events.append(BusinessEventType.PLAN_ACTIVATED,DATE,order(),null,new Actor(dispatcher,"Диспетчер",Actor.Role.DISPATCHER),NOW,clocks.get(null).orElseThrow().clock(),"Передано",Map.of("plan_version",Long.toString(plan),"order_ids",List.of(order())));
        });
        var response=rep.sync(List.of(chain().getFirst()),200);reasons(response,"ASSIGNMENT_CHANGED");assertThat(response.at("/results/0/order").isNull()).isTrue();
    }
    @Test void cyclesAndUnknownDependenciesAreNotApplied() throws Exception {
        var a=UUID.randomUUID();var b=UUID.randomUUID();var c=UUID.randomUUID();
        reasons(rep.sync(List.of(action(a,order(),"EN_ROUTE","5",b,0),action(b,order(),"ARRIVED","5",a,0),action(c,order(),"IN_PROGRESS","5",b,1)),200),
                "OFFLINE_CHAIN_INVALID","OFFLINE_CHAIN_INVALID","DEPENDENCY_CONFLICT");
        reasons(rep.sync(List.of(action(UUID.randomUUID(),order(),"EN_ROUTE","5",UUID.randomUUID(),0)),200),"OFFLINE_CHAIN_INVALID");
        assertThat(version()).isEqualTo(5);
    }
    @Test void otherActorOrOrderCannotBeUsedAsPredecessor() throws Exception {
        var foreign=action(UUID.randomUUID(),input.orders().get(2).id(),"EN_ROUTE","5",null,0);
        browser("sync-b").online(foreign,200);
        reasons(rep.sync(List.of(action(UUID.randomUUID(),order(),"EN_ROUTE","5",(UUID)foreign.get("client_action_id"),1)),200),"OFFLINE_CHAIN_INVALID");
        var own=chain().getFirst();rep.online(own,200);
        reasons(rep.sync(List.of(action(UUID.randomUUID(),input.orders().get(1).id(),"EN_ROUTE","5",(UUID)own.get("client_action_id"),1)),200),"OFFLINE_CHAIN_INVALID");
    }
    @Test void runningPredecessorIsTemporaryAndDoesNotPersistAConflict() throws Exception {
        var first=chain().getFirst();rep.online(first,200);
        db.update("update api_command set status='RUNNING' where idempotency_key=?",first.get("client_action_id"));
        rep.sync(List.of(action(UUID.randomUUID(),order(),"ARRIVED","5",(UUID)first.get("client_action_id"),1)),503);
        assertThat(conflicts()).isZero();assertThat(version()).isEqualTo(6);
    }
    @ParameterizedTest @ValueSource(strings={"status","conflict"})
    void persistenceFailureCannotLeavePartialStateOrAFalseReceipt(String kind) throws Exception {
        var type=kind.equals("status")?BusinessEventType.STATUS_CHANGED:BusinessEventType.OFFLINE_ACTION_CONFLICT;
        if(kind.equals("conflict"))db.update("update service_order set version=6 where id=?",order());
        long before=version();
        doThrow(new IllegalStateException("test-only writer failure")).when(AopTestUtils.<BusinessEventWriter>getUltimateTargetObject(events))
                .append(eq(type),any(),any(),any(),any(),any(),any(),any(),any());
        rep.sync(List.of(chain().getFirst()),500);
        assertThat(version()).isEqualTo(before);assertThat(count("api_command")).isZero();assertThat(conflicts()).isZero();
    }
    @Test void concurrentOnlineAndOfflineDeliveryChangesTheOrderOnce() throws Exception {
        var a=chain().getFirst();var other=browser("sync-a");
        try(var pool=Executors.newFixedThreadPool(2)){
            var direct=pool.submit(()->rep.online(a,200));var offline=pool.submit(()->other.sync(List.of(a),200));
            direct.get(10,TimeUnit.SECONDS);offline.get(10,TimeUnit.SECONDS);
        }
        assertThat(version()).isEqualTo(6);assertThat(count("api_command")).isEqualTo(1);
        assertThat(db.queryForObject("select count(*) from business_event where type='STATUS_CHANGED'",Integer.class)).isEqualTo(1);
    }
    @Test void concurrentBatchesHaveOneEffectPerAction() throws Exception {
        var actions=chain();var other=browser("sync-a");
        try(var pool=Executors.newFixedThreadPool(2)){
            var first=pool.submit(()->rep.sync(actions,200));var second=pool.submit(()->other.sync(actions,200));
            first.get(10,TimeUnit.SECONDS);second.get(10,TimeUnit.SECONDS);
        }
        assertThat(version()).isEqualTo(9);assertThat(count("api_command")).isEqualTo(4);assertThat(conflicts()).isZero();
    }
    @Test void schemaAndHttpSecurityArePreserved() throws Exception {
        rep.send("POST","/api/sync",Map.of("actions",List.of()),Map.of(),400);
        admin.send("POST","/api/sync",Map.of("actions",List.of()),Map.of("X-Scenario-ID",generation.toString()),403);
        rep.send("POST","/api/sync",Map.of("actions",List.of()),Map.of("X-Scenario-ID",UUID.randomUUID().toString()),409);
        rep.send("POST","/api/sync",Map.of(),Map.of("X-Scenario-ID",generation.toString()),400);
        rep.send("POST","/api/sync",Map.of("actions",List.of(Map.of("status","EN_ROUTE"))),Map.of("X-Scenario-ID",generation.toString()),400);
        var noCsrf=rep.csrf;rep.csrf=null;rep.sync(List.of(),403);rep.csrf=noCsrf;
        var anonymous=new Browser();browsers.add(anonymous);anonymous.send("GET","/api/me",null,Map.of(),401);
        anonymous.sync(List.of(),401);
        var empty=rep.sync(List.of(),200);assertThat(empty.get("results").size()).isZero();
    }
    @Test void deactivatedAccountCannotReplaySuccessfulAction() throws Exception {
        var actions=List.of(chain().getFirst());rep.sync(actions,200);
        db.update("update app_user set enabled=false,courier_id=null where id=?",representative);
        rep.sync(actions,401);assertThat(version()).isEqualTo(6);
    }

    @Test void sameIdTwiceHasOneEffectButDifferentContentRejectsBeforeProcessing() throws Exception {
        var a=chain().getFirst();var changed=new LinkedHashMap<>(a);changed.put("reason","Другое действие");
        rep.sync(List.of(a,changed),409);assertThat(version()).isEqualTo(5);
        var r=rep.sync(List.of(a,a),200);
        assertThat(r.get("results")).extracting(n->n.get("result").asString()).containsExactly("APPLIED","DUPLICATE");
        assertThat(version()).isEqualTo(6);
    }
    @Test void laterIndependentVersionChangeIsNotHiddenByThePredecessor() throws Exception {
        var chain=chain();rep.sync(List.of(chain.getFirst()),200);
        db.update("update service_order set version=7 where id=?",order());
        reasons(rep.sync(chain.subList(1,4),200),"VERSION_CONFLICT","DEPENDENCY_CONFLICT","DEPENDENCY_CONFLICT");
        assertThat(version()).isEqualTo(7);
    }
    @Test void cancelledOrFinishedOrderIsNotRestoredByAnOldAction() throws Exception {
        db.update("update service_order set status='COMPLETED' where id=?",order());
        reasons(rep.sync(List.of(chain().getFirst()),200),"INVALID_STATUS_TRANSITION");
        assertThat(version()).isEqualTo(5);
    }
    @Test void routeOrderIsRecheckedAndStartedMeetingCanFinishAfterDayRefusal() throws Exception {
        UUID second=input.orders().get(1).id();
        reasons(rep.sync(List.of(action(UUID.randomUUID(),second,"EN_ROUTE","5",null,0)),200),"INVALID_STATUS_TRANSITION");
        tx(()->{
            db.update("update service_order set status='IN_PROGRESS' where id=?",second);
            db.update("update courier set is_available=false where id=?",input.couriers().getFirst().id());
            events.append(BusinessEventType.COURIER_REFUSED,DATE,null,input.couriers().getFirst().id(),
                    new Actor(representative,"Представитель A",Actor.Role.REPRESENTATIVE),AT,clocks.get(null).orElseThrow().clock(),"Отказ на день",Map.of("order_ids",List.of(order())));
        });
        reasons(rep.sync(List.of(action(UUID.randomUUID(),second,"COMPLETED","5",null,1)),200),(String)null);
        reasons(rep.sync(List.of(chain().getFirst()),200),"REFUSAL_ALREADY_ACCEPTED");
        assertThat(db.queryForObject("select is_available from courier where id=?",Boolean.class,input.couriers().getFirst().id())).isFalse();
    }
    @ParameterizedTest @ValueSource(ints={-90000,7200})
    void invalidModelTimeIsAConflictWithOriginalAttemptAndNoFakeChanges(int seconds) throws Exception {
        reasons(rep.sync(List.of(action(UUID.randomUUID(),order(),"EN_ROUTE","5",null,seconds)),200),"INVALID_OCCURRED_AT");
        assertThat(version()).isEqualTo(5);
        assertThat(db.queryForObject("select payload->'attempt'->>'occurred_at' from business_event where type='OFFLINE_ACTION_CONFLICT'",String.class))
                .isEqualTo(AT.plusSeconds(seconds).toString());
        assertThat(db.queryForObject("select payload ? 'changes' from business_event where type='OFFLINE_ACTION_CONFLICT'",Boolean.class)).isFalse();
    }
    @Test void firstValidChildWinsAndOnlyItsBranchContinues() throws Exception {
        var path=chain();var parent=(UUID)path.getFirst().get("client_action_id");
        var loser=UUID.randomUUID();
        var packet=List.of(path.getFirst(),path.get(1),action(loser,order(),"ARRIVED","5",parent,60),
                action(UUID.randomUUID(),order(),"IN_PROGRESS","5",loser,120),
                path.get(2),path.get(3),action(UUID.randomUUID(),input.orders().get(1).id(),"EN_ROUTE","5",null,240));
        var response=rep.sync(packet,200);
        reasons(response,null,null,"VERSION_CONFLICT","DEPENDENCY_CONFLICT",null,null,null);
        assertThat(response.get("results")).extracting(n->n.get("result").asString())
            .containsExactly("APPLIED","APPLIED","CONFLICT","CONFLICT","APPLIED","APPLIED","APPLIED");
        reasons(rep.sync(packet,200),null,null,"VERSION_CONFLICT","DEPENDENCY_CONFLICT",null,null,null);
        assertThat(version()).isEqualTo(9);assertThat(conflicts()).isEqualTo(2);assertThat(count("api_command")).isEqualTo(7);
    }

    @Test void rejectedFirstChildDoesNotConsumeParentVersion() throws Exception {
        var path=chain();var parent=(UUID)path.getFirst().get("client_action_id");
        var bad=action(UUID.randomUUID(),order(),"IN_PROGRESS","5",parent,1);
        var packet=List.of(path.getFirst(),bad,path.get(1),path.get(1));
        var response=rep.sync(packet,200);
        reasons(response,null,"INVALID_STATUS_TRANSITION",null,null);
        assertThat(response.at("/results/3/result").asString()).isEqualTo("DUPLICATE");
        assertThat(version()).isEqualTo(7);assertThat(conflicts()).isOne();
    }

    @Test void concurrentSiblingsConsumeTheConfirmedVersionOnlyOnce() throws Exception {
        var path=chain();var other=browser("sync-a");
        rep.online(path.getFirst(),200);
        var sibling=new LinkedHashMap<>(path.get(1));sibling.put("client_action_id",UUID.randomUUID());
        try(var pool=Executors.newFixedThreadPool(2)){
            var start=new CyclicBarrier(2);
            var first=pool.submit(()->{start.await(5,TimeUnit.SECONDS);return rep.sync(List.of(path.get(1)),200);});
            var second=pool.submit(()->{start.await(5,TimeUnit.SECONDS);return other.sync(List.of(sibling),200);});
            assertThat(List.of(first.get(10,TimeUnit.SECONDS),second.get(10,TimeUnit.SECONDS)))
                .extracting(n->n.at("/results/0/result").asString()).containsExactlyInAnyOrder("APPLIED","CONFLICT");
        }
        assertThat(version()).isEqualTo(7);assertThat(conflicts()).isOne();assertThat(count("api_command")).isEqualTo(3);
    }

    @Test void resetInvalidatesTheSessionEvenWhenTheNewGenerationReusesCourierIds() throws Exception {
        var original=chain();rep.sync(List.of(original.getFirst()),200);
        admin.send("POST","/api/demo/reset",null,Map.of("X-Scenario-ID",generation.toString(),"Idempotency-Key",UUID.randomUUID().toString()),202);
        commands.execute(commands.claim(Set.of("SCENARIO_RESET")).orElseThrow());
        UUID old=generation;generation=clocks.get(null).orElseThrow().clock().scenarioId();
        tx(()->writer.load(generation,input,NOW,Instant.now(),0,"greedy"));
        accounts.register(generation,"sync-a",password,"Новый представитель",input.couriers().getFirst().id());
        rep.sync(original,401);
        var fresh=browser("sync-a");
        fresh.send("POST","/api/sync",Map.of("actions",original),Map.of("X-Scenario-ID",old.toString()),409);
        assertThat(conflicts()).isZero();
    }

    @Test void timestampAloneCannotOverturnCancellation() throws Exception {
        db.update("update service_order set status='CANCELLED',version=6 where id=?",order());
        var packet=List.of(action(UUID.randomUUID(),order(),"COMPLETED","5",null,180));
        reasons(rep.sync(packet,200),"ORDER_CANCELLED");
        reasons(rep.sync(packet,200),"ORDER_CANCELLED");
        assertThat(version()).isEqualTo(6);assertThat(conflicts()).isOne();assertThat(count("api_command")).isOne();
    }

    // Пока нет команды клиентской отмены, моделируем только её атомарную запись после реальных HTTP-переходов.
    private Map<String,Object> cancelStartedMeeting(int completionSeconds) throws Exception {
        var path=chain();
        for(var step:path)step.put("occurred_at",NOW);
        reasons(rep.sync(path.subList(0,3),200),null,null,null);
        db.update("update scenario_state set model_anchor_at=?",Timestamp.from(NOW.plusSeconds(60)));
        tx(()->{
            assertThat(db.update("update service_order set status='CANCELLED',version=9 where id=? and version=8 and status='IN_PROGRESS'",order())).isOne();
            var clock=clocks.get(null).orElseThrow().clock();
            assertThat(clock.now()).isEqualTo(NOW.plusSeconds(60));
            events.append(BusinessEventType.STATUS_CHANGED,DATE,order(),input.couriers().getFirst().id(),
                new Actor(dispatcher,"Диспетчер",Actor.Role.DISPATCHER),clock.now(),clock,"Отмена",
                Map.of("changes",List.of(Map.of("field","status","before","IN_PROGRESS","after","CANCELLED"),
                                      Map.of("field","version","before","8","after","9"))));
        });
        db.update("update scenario_state set model_anchor_at=?",Timestamp.from(NOW.plusSeconds(120)));
        path.getLast().put("occurred_at",NOW.plusSeconds(completionSeconds));
        return path.getLast();
    }

    @ParameterizedTest @ValueSource(booleans={true,false})
    void confirmedCompletionPrecedesCancellationAndIsAppliedOnlyOnce(boolean linked) throws Exception {
        var step=cancelStartedMeeting(59);
        if(!linked){
            // Представитель мог уйти офлайн только после получения новой версии IN_PROGRESS.
            step.put("previous_action_id",null);
            step.put("base_version","8");
        }
        var result=rep.sync(List.of(step),200);
        assertThat(result.at("/results/0/result").asString()).isEqualTo("APPLIED");
        assertThat(result.at("/results/0/order/status").asString()).isEqualTo("COMPLETED");
        assertThat(rep.sync(List.of(step),200).at("/results/0/result").asString()).isEqualTo("DUPLICATE");
        rep.online(step,200);
        assertThat(version()).isEqualTo(10);assertThat(conflicts()).isZero();
        assertThat(db.queryForObject("select count(*) from business_event where type='STATUS_CHANGED'",Integer.class)).isEqualTo(5);
    }

    @ParameterizedTest @ValueSource(ints={60,61})
    void simultaneousOrLaterCompletionCannotReplaceCancellation(int seconds) throws Exception {
        var packet=List.of(cancelStartedMeeting(seconds));
        reasons(rep.sync(packet,200),"ORDER_CANCELLED");reasons(rep.sync(packet,200),"ORDER_CANCELLED");
        assertThat(version()).isEqualTo(9);assertThat(conflicts()).isOne();
    }

    @ParameterizedTest @ValueSource(strings={"missing-start","changed-version","missing-version","other-plan"})
    void incompleteOrSupersededProofKeepsCancellation(String problem) throws Exception {
        var packet=List.of(cancelStartedMeeting(59));
        switch(problem){
            case "missing-start" -> db.update("delete from business_event where type='STATUS_CHANGED' and payload->'changes' @> '[{\"after\":\"IN_PROGRESS\"}]'::jsonb");
            case "changed-version" -> db.update("update service_order set version=10 where id=?",order());
            case "missing-version" -> db.update("update business_event set payload=payload #- '{changes,1}' where reason='Отмена'");
            case "other-plan" -> db.update("update api_command set result=jsonb_set(result,'{order,assignment,plan_version}','\"999999\"') where result->'order'->>'status'='IN_PROGRESS'");
        }
        long before=version();
        reasons(rep.sync(packet,200),"ORDER_CANCELLED");reasons(rep.sync(packet,200),"ORDER_CANCELLED");
        assertThat(version()).isEqualTo(before);assertThat(conflicts()).isOne();
    }

    @Test void modelAndTechnicalTimestampsAreStoredSeparately() throws Exception {
        rep.sync(List.of(chain().getFirst()),200);
        assertThat(db.queryForObject("select created_at from api_command",java.sql.Timestamp.class).toInstant()).isEqualTo(NOW);
        var received=Instant.parse(db.queryForObject("select request#>>'{execution,received_at}' from api_command",String.class));
        var recorded=Instant.parse(db.queryForObject("select request#>>'{execution,recorded_at}' from api_command",String.class));
        assertThat(recorded).isAfterOrEqualTo(received);assertThat(recorded).isBefore(AT);
        assertThat(db.queryForObject("select occurred_at from business_event where type='STATUS_CHANGED'",java.sql.Timestamp.class).toInstant()).isEqualTo(AT);
    }
    @Test void outOfCalendarTimestampIsRejectedWithoutAStorageFailure() throws Exception {
        var a=chain().getFirst();a.put("occurred_at",Instant.MAX.toString());
        reasons(rep.sync(List.of(a),200),"INVALID_OCCURRED_AT");assertThat(version()).isEqualTo(5);
    }

    @Test void largeVersionsRemainDecimalStringsAndNumericInputIsRejected() throws Exception {
        String version="9007199254740993";
        db.update("update service_order set version=? where id=?",Long.parseLong(version),order());
        var a=action(UUID.randomUUID(),order(),"EN_ROUTE",version,null,0);
        var response=rep.sync(List.of(a),200);
        assertThat(response.at("/results/0/order/version").isString()).isTrue();
        assertThat(response.at("/results/0/order/version").asString()).isEqualTo("9007199254740994");
        a.put("client_action_id",UUID.randomUUID());a.put("base_version",9007199254740994L);
        rep.sync(List.of(a),400);
    }

    @Test void predecessorOfAnotherGenerationIsNotAccepted() throws Exception {
        var first=chain().getFirst();rep.online(first,200);
        db.update("update api_command set scenario_id=? where idempotency_key=?",UUID.randomUUID(),first.get("client_action_id"));
        reasons(rep.sync(List.of(action(UUID.randomUUID(),order(),"ARRIVED","5",(UUID)first.get("client_action_id"),1)),200),"OFFLINE_CHAIN_INVALID");
        assertThat(version()).isEqualTo(6);
    }

    @Test void newlyActivatedRouteOrderIsUsedInsteadOfTheOfflineRoute() throws Exception {
        tx(()->{
            var courier=input.couriers().getFirst().id();var route=UUID.randomUUID();
            long plan=db.queryForObject("select nextval('planning_run_plan_version_seq')",Long.class);
            db.update("insert into planning_run(plan_version,request_id,run_type,event_type,algorithm,plan_date,model_now,created_at,metrics) values (?,?,'REASSIGN','COURIER_DELAYED','GREEDY',?,?,?,'{\"total_distance_m\":200,\"violated_windows\":0,\"unassigned_count\":0,\"solve_time_ms\":1}')",plan,UUID.randomUUID(),DATE,Timestamp.from(NOW),Timestamp.from(NOW));
            db.update("update route set is_active=false where courier_id=?",courier);
            db.update("insert into route(id,courier_id,plan_date,plan_version,is_active,algorithm,total_distance_m,violated_windows,created_at) values (?,?,?,?,true,'GREEDY',200,0,?)",route,courier,DATE,plan,Timestamp.from(NOW));
            db.update("insert into route_stop values (?,1,'OFFICE',null,?,?,?,0,0)",route,input.offices().getFirst().id(),Timestamp.from(AT),Timestamp.from(AT));
            for(int n=0;n<2;n++) {
                UUID id=input.orders().get(1-n).id();
                db.update("insert into route_stop values (?,?,'ORDER',?,null,?,?,100,0)",route,n+2,id,Timestamp.from(AT.plusSeconds(n*600)),Timestamp.from(AT.plusSeconds((n+1)*600)));
                db.update("insert into assignment values (?,?,?,?,5,'NEAREST','Новый порядок','SYSTEM',?)",id,courier,route,plan,Timestamp.from(NOW));
            }
            events.append(BusinessEventType.PLAN_ACTIVATED,DATE,null,courier,new Actor(dispatcher,"Диспетчер",Actor.Role.DISPATCHER),NOW,
                    clocks.get(null).orElseThrow().clock(),"Новый маршрут",Map.of("plan_version",Long.toString(plan),"order_ids",List.of(order(),input.orders().get(1).id())));
        });
        reasons(rep.sync(List.of(chain().getFirst()),200),"INVALID_STATUS_TRANSITION");
        assertThat(version()).isEqualTo(5);
    }

    @Test void severalUnknownReferencesAreInvalidRatherThanAnAmbiguousBranch() throws Exception {
        var missing=UUID.randomUUID();
        reasons(rep.sync(List.of(action(UUID.randomUUID(),order(),"EN_ROUTE","5",missing,0),
                action(UUID.randomUUID(),order(),"ARRIVED","5",missing,1)),200),"OFFLINE_CHAIN_INVALID","OFFLINE_CHAIN_INVALID");
        assertThat(version()).isEqualTo(5);
    }
    @Test void knownRejectedParentRejectsBothChildrenWithoutChoosingABranch() throws Exception {
        db.update("update service_order set version=6 where id=?",order());
        var root=chain().getFirst();rep.sync(List.of(root),200);var previous=(UUID)root.get("client_action_id");
        reasons(rep.sync(List.of(action(UUID.randomUUID(),order(),"ARRIVED","5",previous,1),
                action(UUID.randomUUID(),order(),"ARRIVED","5",previous,2)),200),"DEPENDENCY_CONFLICT","DEPENDENCY_CONFLICT");
        reasons(rep.sync(List.of(root,action(UUID.randomUUID(),order(),"ARRIVED","5",previous,3),
                action(UUID.randomUUID(),order(),"ARRIVED","5",previous,4)),200),"VERSION_CONFLICT","DEPENDENCY_CONFLICT","DEPENDENCY_CONFLICT");
    }
    @Test void earlierOnlineChildWinsEvenIfItIsLastInTheBatch() throws Exception {
        var path=chain();rep.online(path.getFirst(),200);rep.online(path.get(1),200);
        var sibling=new LinkedHashMap<>(path.get(1));sibling.put("client_action_id",UUID.randomUUID());
        var result=rep.sync(List.of(sibling,path.get(1)),200);
        reasons(result,"VERSION_CONFLICT",null);
        assertThat(result.at("/results/1/result").asString()).isEqualTo("DUPLICATE");
        rep.online(sibling,409);
        assertThat(version()).isEqualTo(7);assertThat(count("api_command")).isEqualTo(3);assertThat(conflicts()).isOne();
    }

    @Test void invalidCrossOrderLinkDoesNotBlockAValidSameOrderContinuation() throws Exception {
        var root=chain().getFirst();var previous=(UUID)root.get("client_action_id");
        reasons(rep.sync(List.of(root,action(UUID.randomUUID(),order(),"ARRIVED","5",previous,1),
                action(UUID.randomUUID(),input.orders().get(1).id(),"EN_ROUTE","5",previous,1)),200),null,null,"OFFLINE_CHAIN_INVALID");
        assertThat(version()).isEqualTo(7);
    }

    @Test void resetBetweenActionsDoesNotAllowTheRemainingPrefixIntoANewGeneration() throws Exception {
        var actions=chain();var firstKey=(UUID)actions.getFirst().get("client_action_id");
        var committed=new CountDownLatch(1);var proceed=new CountDownLatch(1);
        doAnswer(call->{
            var outcome=call.callRealMethod();
            if(firstKey.equals(call.getArgument(1))) {
                committed.countDown();
                if(!proceed.await(10,TimeUnit.SECONDS))throw new IllegalStateException("test latch timeout");
            }
            return outcome;
        }).when(statuses).submit(any(),any(),any(),any(),any(),any());
        try(var executor=Executors.newSingleThreadExecutor()) {
            var request=executor.submit(()->rep.sync(actions,401));
            try {
                assertThat(committed.await(8,TimeUnit.SECONDS)).isTrue();
                admin.send("POST","/api/demo/reset",null,Map.of("X-Scenario-ID",generation.toString(),"Idempotency-Key",UUID.randomUUID().toString()),202);
                commands.execute(commands.claim(Set.of("SCENARIO_RESET")).orElseThrow());
            } finally {proceed.countDown();}
            request.get(10,TimeUnit.SECONDS);
        }
        assertThat(count("service_order")).isZero();assertThat(count("assignment")).isZero();assertThat(conflicts()).isZero();
        assertThat(db.queryForObject("select count(*) from api_command where type='ORDER_STATUS'",Integer.class)).isZero();
        assertThat(clocks.get(null).orElseThrow().clock().scenarioId()).isNotEqualTo(generation);
    }
    @Test void completionAtCancellationTimeKeepsCancellationAndRejectsDependents() throws Exception {
        var cancellation=AT;
        tx(()->{
            db.update("update service_order set status='CANCELLED',version=6 where id=?",order());
            events.append(BusinessEventType.STATUS_CHANGED,DATE,order(),input.couriers().getFirst().id(),
                    new Actor(dispatcher,"Диспетчер",Actor.Role.DISPATCHER),cancellation,
                    new com.routeroad.shared.api.dto.Clock(generation,cancellation,0,clocks.get(null).orElseThrow().clock().revision()),
                    "Отменено",Map.of("changes",List.of(Map.of("field","status","before","ASSIGNED","after","CANCELLED"))));
        });
        reasons(rep.sync(chain(),200),"ORDER_CANCELLED","DEPENDENCY_CONFLICT","DEPENDENCY_CONFLICT","DEPENDENCY_CONFLICT");
        assertThat(version()).isEqualTo(6);
    }

    @Test void cancellationDoesNotTurnOtherwiseValidHistoricalArrivalIntoAnInvalidTimestamp() throws Exception {
        tx(()->{
            db.update("update service_order set status='CANCELLED',version=6 where id=?",order());
            events.append(BusinessEventType.STATUS_CHANGED,DATE,order(),input.couriers().getFirst().id(),
                    new Actor(dispatcher,"Диспетчер",Actor.Role.DISPATCHER),NOW,
                    clocks.get(null).orElseThrow().clock(),"Отменено",Map.of("changes",List.of(Map.of("field","status","before","ASSIGNED","after","CANCELLED"))));
        });
        reasons(rep.sync(List.of(chain().getFirst()),200),"ORDER_CANCELLED");
        assertThat(version()).isEqualTo(6);
    }
}
