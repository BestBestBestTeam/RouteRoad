package com.routeroad;

import com.routeroad.execution.application.service.BusinessEventWriter;
import com.routeroad.execution.domain.BusinessEventType;
import com.routeroad.orders.application.service.OrderQueryService;
import com.routeroad.shared.api.dto.Actor;
import com.routeroad.shared.api.dto.Clock;
import com.routeroad.simulation.application.interfaces.ScenarioMutationGuard;
import org.junit.jupiter.api.*;
import org.junit.jupiter.api.condition.EnabledIfEnvironmentVariable;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.core.io.ClassPathResource;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.jdbc.datasource.init.ScriptUtils;
import org.springframework.test.annotation.DirtiesContext;
import org.springframework.test.context.*;
import org.springframework.transaction.PlatformTransactionManager;
import org.springframework.transaction.support.TransactionTemplate;
import javax.sql.DataSource;
import java.time.*;
import java.util.*;
import java.util.concurrent.*;
import static org.assertj.core.api.Assertions.*;

@SpringBootTest(properties="routeroad.commands.worker.enabled=false")
@ActiveProfiles("local")
@EnabledIfEnvironmentVariable(named="ROUTEROAD_REPOSITORY_TESTS",matches="true")
@TestInstance(TestInstance.Lifecycle.PER_CLASS)
@DirtiesContext(classMode=DirtiesContext.ClassMode.AFTER_CLASS)
class ActivationOrderPostgresTests {
    private static final String SCHEMA="activation_test_"+UUID.randomUUID().toString().replace("-", "");
    private static final LocalDate DATE=LocalDate.of(2099,11,9);
    private static final long PLAN=9000000000000000001L;
    private static final Instant NOW=Instant.parse("2099-11-09T09:00:00Z");
    @DynamicPropertySource static void isolated(DynamicPropertyRegistry props) {
        String url=System.getenv("DB_URL");
        props.add("spring.datasource.url",()->url+(url.contains("?")?"&":"?")+"currentSchema="+SCHEMA);
        props.add("spring.flyway.default-schema",()->SCHEMA);
    }
    @Autowired DataSource dataSource;
    @Autowired JdbcTemplate jdbc;
    @Autowired BusinessEventWriter events;
    @Autowired ScenarioMutationGuard guard;
    @Autowired PlatformTransactionManager transactions;
    @Autowired OrderQueryService orders;
    static UUID id(int g,int n){return UUID.fromString("a0f8d%03x-0000-4000-8000-%012x".formatted(g,n));}
    @BeforeEach void fixture() throws Exception {
        try(var c=dataSource.getConnection()){ScriptUtils.executeSqlScript(c,new ClassPathResource("repository-fixtures.sql"));}
        jdbc.update("update business_event set created_at=?,occurred_at=?",java.sql.Timestamp.from(NOW),java.sql.Timestamp.from(NOW));
    }
    @AfterEach void cleanup(){
        assertThat(jdbc.queryForObject("select current_schema()",String.class)).isEqualTo(SCHEMA);
        for(String table:List.of("alert_order","alert","business_event","api_command","assignment","route_stop","route","planning_run","service_order","app_user","courier","office","scenario_state"))jdbc.update("delete from "+table);
    }
    @AfterAll void dropPrivateSchema() throws Exception {
        try(var c=dataSource.getConnection()){c.setSchema("public");try(var s=c.createStatement()){s.execute("drop schema "+SCHEMA+" cascade");}}
    }
    UUID append(long plan){return events.append(BusinessEventType.PLAN_ACTIVATED,DATE,null,null,new Actor(null,"Система",Actor.Role.SYSTEM),NOW,
            new Clock(id(0xb00,1),NOW,0,1L),"Test confirmation",Map.of("plan_version",plan,"order_ids",List.of(id(0x300,1))));}
    @Test void pausedModelTimeUnassignmentPartialAndReverseRunOrderUseOnlyConfirmationSequence(){
        jdbc.update("insert into assignment(order_id,plan_version,source_order_version,reason_code,reason_text,decided_by,created_at) values(?,?,1,'NO_CAPACITY','None','SYSTEM',?)",id(0x300,1),PLAN+1,java.sql.Timestamp.from(NOW));
        var tx=new TransactionTemplate(transactions);
        UUID unassigned=tx.execute(s->{guard.lock();return append(PLAN+1);});
        var order=orders.get(DATE,null,null,null,null,1,100).items().stream().filter(o->o.id().equals(id(0x300,1))).findFirst().orElseThrow();
        assertThat(order.assignment().courierId()).isNull();assertThat(order.assignment().planVersion()).isEqualTo(PLAN+1);
        UUID assigned=tx.execute(s->{guard.lock();return append(PLAN);});
        order=orders.get(DATE,null,null,null,null,1,100).items().stream().filter(o->o.id().equals(id(0x300,1))).findFirst().orElseThrow();
        assertThat(order.assignment().courierId()).isEqualTo(id(0x200,1));assertThat(order.assignment().planVersion()).isEqualTo(PLAN);
        assertThat(jdbc.queryForObject("select activation_seq from business_event where id=?",Long.class,assigned))
                .isGreaterThan(jdbc.queryForObject("select activation_seq from business_event where id=?",Long.class,unassigned));
        assertThat(orders.get(DATE,null,null,null,null,1,100).items().stream().filter(o->o.id().equals(id(0x300,2))).findFirst().orElseThrow().assignment().planVersion()).isEqualTo(PLAN+1);
    }
    @Test void writerRequiresBarrierAndRollbackDoesNotReuseOrdinal(){
        var tx=new TransactionTemplate(transactions);
        assertThatThrownBy(()->tx.executeWithoutResult(s->append(PLAN))).isInstanceOf(IllegalStateException.class);
        UUID rolled=tx.execute(s->{guard.lock();var event=append(PLAN);s.setRollbackOnly();return event;});
        long used=jdbc.queryForObject("select last_value from business_event_activation_seq",Long.class);
        assertThat(jdbc.queryForObject("select count(*) from business_event where id=?",Integer.class,rolled)).isZero();
        UUID committed=tx.execute(s->{guard.lock();return append(PLAN);});
        assertThat(jdbc.queryForObject("select activation_seq from business_event where id=?",Long.class,committed)).isGreaterThan(used);
    }
    @Test void concurrentConfirmationsAllocateOnlyAfterPreviousCommit() throws Exception {
        var firstEntered=new CountDownLatch(1);var release=new CountDownLatch(1);var attempted=new CountDownLatch(1);
        try(var pool=Executors.newFixedThreadPool(2)){
            var first=pool.submit(()->new TransactionTemplate(transactions).execute(s->{guard.lock();UUID event=append(PLAN);firstEntered.countDown();await(release);return event;}));
            try {
                assertThat(firstEntered.await(5,TimeUnit.SECONDS)).isTrue();
                var second=pool.submit(()->new TransactionTemplate(transactions).execute(s->{attempted.countDown();guard.lock();return append(PLAN+1);}));
                assertThat(attempted.await(5,TimeUnit.SECONDS)).isTrue();
                assertThatThrownBy(()->second.get(100,TimeUnit.MILLISECONDS)).isInstanceOf(TimeoutException.class);
                release.countDown();UUID a=first.get(5,TimeUnit.SECONDS),b=second.get(5,TimeUnit.SECONDS);
                assertThat(jdbc.queryForObject("select activation_seq from business_event where id=?",Long.class,b))
                        .isGreaterThan(jdbc.queryForObject("select activation_seq from business_event where id=?",Long.class,a));
            } finally {release.countDown();}
        }
    }
    @Test void sequenceCannotBeMissingNonpositiveDuplicatedOrSetForOtherEvent(){
        assertThatThrownBy(()->jdbc.update("update business_event set activation_seq=null where type='PLAN_ACTIVATED'")).isInstanceOf(org.springframework.dao.DataIntegrityViolationException.class);
        assertThatThrownBy(()->jdbc.update("update business_event set activation_seq=0 where type='PLAN_ACTIVATED'")).isInstanceOf(org.springframework.dao.DataIntegrityViolationException.class);
        assertThatThrownBy(()->jdbc.update("update business_event set activation_seq=(select min(activation_seq) from business_event) where type='PLAN_ACTIVATED'")).isInstanceOf(org.springframework.dao.DataIntegrityViolationException.class);
        assertThatThrownBy(()->jdbc.update("update business_event set activation_seq=999 where type='ORDER_REFUSED'")).isInstanceOf(org.springframework.dao.DataIntegrityViolationException.class);
    }
    static void await(CountDownLatch latch){try{if(!latch.await(5,TimeUnit.SECONDS))throw new IllegalStateException("Test timeout");}catch(InterruptedException e){Thread.currentThread().interrupt();throw new IllegalStateException(e);}}
}
