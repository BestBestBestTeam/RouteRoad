package com.routeroad;

import org.flywaydb.core.Flyway;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.condition.EnabledIfEnvironmentVariable;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.core.io.ClassPathResource;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.jdbc.datasource.SingleConnectionDataSource;
import org.springframework.jdbc.datasource.init.ScriptUtils;
import org.springframework.test.context.ActiveProfiles;
import javax.sql.DataSource;
import java.util.UUID;
import static org.assertj.core.api.Assertions.*;

@SpringBootTest
@ActiveProfiles("local")
@EnabledIfEnvironmentVariable(named="ROUTEROAD_REPOSITORY_TESTS", matches="true")
class FlywayV5PostgresTests {
    @Autowired DataSource dataSource;
    @Autowired JdbcTemplate jdbc;
    @Autowired Flyway flyway;

    @Test void freshSchemaIsValidatedAndRepeatMigrationDoesNothing() {
        flyway.validate();
        assertThat(flyway.info().current().getVersion().getVersion()).isEqualTo("6");
        assertThat(flyway.migrate().migrationsExecuted).isZero();
        assertThat(jdbc.queryForObject("select count(*) from information_schema.tables where table_schema=current_schema() and table_name<>'flyway_schema_history'",Integer.class)).isEqualTo(13);
    }

    @Test void populatedV4PreservesAuthorsAndBackfillsOldDeterministicOrder() throws Exception {
        String schema="lifecycle_upgrade_"+UUID.randomUUID().toString().replace("-", "");
        try {
            Flyway.configure().dataSource(dataSource).schemas(schema).target("3").load().migrate();
            try(var c=dataSource.getConnection()) {
                c.setSchema(schema);
                try { ScriptUtils.executeSqlScript(c,new ClassPathResource("enum-v3-fixture.sql")); }
                finally { c.setSchema("public"); }
            }
            Flyway.configure().dataSource(dataSource).schemas(schema).target("4").load().migrate();
            try(var c=dataSource.getConnection()) {
                c.setSchema(schema);
                try {
                    var db=new JdbcTemplate(new SingleConnectionDataSource(c,true));
                    db.update("insert into business_event select md5('later-event')::uuid,type,service_date,order_id,courier_id,actor_id,occurred_at,created_at+interval '1 minute',reason,payload from business_event where id=md5('event')::uuid");
                    db.update("insert into business_event select md5('same-time-event')::uuid,type,service_date,order_id,courier_id,actor_id,occurred_at,created_at,reason,payload from business_event where id=md5('later-event')::uuid");
                    var authors=db.queryForList("select * from app_user order by id");
                    var commands=db.queryForList("select * from api_command order by id");
                    var sequence=db.queryForMap("select last_value,is_called from planning_run_plan_version_seq");
                    var oldWinner=db.queryForObject("select id from business_event where type='PLAN_ACTIVATED' order by created_at desc,id desc limit 1",UUID.class);
                    var v5=Flyway.configure().dataSource(dataSource).schemas(schema).target("5").load();
                    assertThat(v5.migrate().migrationsExecuted).isEqualTo(1);
                    assertThat(db.queryForList("select id,login,password_hash,name,role,courier_id from app_user order by id")).isEqualTo(authors);
                    assertThat(db.queryForList("select * from api_command order by id")).isEqualTo(commands);
                    assertThat(db.queryForObject("select bool_and(enabled) from app_user",Boolean.class)).isTrue();
                    assertThat(db.queryForMap("select last_value,is_called from planning_run_plan_version_seq")).isEqualTo(sequence);
                    assertThat(db.queryForObject("select id from business_event where type='PLAN_ACTIVATED' order by activation_seq desc limit 1",UUID.class)).isEqualTo(oldWinner);
                    long maximum=db.queryForObject("select max(activation_seq) from business_event",Long.class);
                    assertThat(db.queryForObject("select nextval('business_event_activation_seq')",Long.class)).isGreaterThan(maximum);
                    assertThat(db.queryForObject("select cache_size from pg_sequences where schemaname=current_schema() and sequencename='business_event_activation_seq'",Long.class)).isEqualTo(1);
                    assertThatThrownBy(()->db.update("update business_event set activation_seq=null where type='PLAN_ACTIVATED'")).isInstanceOf(org.springframework.dao.DataIntegrityViolationException.class);
                    assertThatThrownBy(()->db.update("update business_event set activation_seq=0 where type='PLAN_ACTIVATED'")).isInstanceOf(org.springframework.dao.DataIntegrityViolationException.class);
                    assertThatThrownBy(()->db.update("update business_event set activation_seq=1 where type='PLAN_ACTIVATED'")).isInstanceOf(org.springframework.dao.DataIntegrityViolationException.class);
                    assertThatThrownBy(()->db.update("update app_user set courier_id=null where role='REPRESENTATIVE'")).isInstanceOf(org.springframework.dao.DataIntegrityViolationException.class);
                    db.update("update app_user set enabled=false,courier_id=null where role='REPRESENTATIVE'");
                    assertThatThrownBy(()->db.update("update app_user set enabled=true where role='REPRESENTATIVE'")).isInstanceOf(org.springframework.dao.DataIntegrityViolationException.class);
                    assertThat(db.queryForList("select * from api_command order by id")).isEqualTo(commands);
                    assertThat(v5.migrate().migrationsExecuted).isZero();
                    var v6=Flyway.configure().dataSource(dataSource).schemas(schema).target("6").load();
                    assertThat(v6.migrate().migrationsExecuted).isEqualTo(1);
                    assertThat(db.queryForObject("select bool_and(road_coordinates is null) from route",Boolean.class)).isTrue();
                    for (String invalid : java.util.List.of("[]", "[[82,55]]", "[[82,55],null]",
                            "[[82,55],[82,91]]", "[[82,55],[181,55]]", "[[82,55],[82,55,1]]")) {
                        assertThatThrownBy(() -> db.update("update route set road_coordinates=cast(? as jsonb)",invalid))
                                .isInstanceOf(org.springframework.dao.DataIntegrityViolationException.class);
                    }
                } finally { c.setSchema("public"); }
            }
        } finally { jdbc.execute("drop schema if exists "+schema+" cascade"); }
    }
}
