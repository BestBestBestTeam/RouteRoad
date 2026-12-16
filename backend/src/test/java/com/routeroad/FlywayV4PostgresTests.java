package com.routeroad;

import com.routeroad.execution.domain.AlertKind;
import com.routeroad.execution.domain.AlertOrderStatus;
import com.routeroad.execution.domain.AlertScope;
import com.routeroad.execution.domain.AlertSeverity;
import com.routeroad.execution.domain.AlertStatus;
import com.routeroad.planning.domain.PlanningAlgorithm;
import com.routeroad.shared.domain.ApiCommandStatus;
import com.routeroad.shared.domain.AppUserRole;
import org.flywaydb.core.Flyway;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.condition.EnabledIfEnvironmentVariable;
import org.postgresql.util.PSQLException;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.core.io.ClassPathResource;
import org.springframework.dao.DataIntegrityViolationException;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.jdbc.datasource.SingleConnectionDataSource;
import org.springframework.jdbc.datasource.init.ScriptUtils;
import org.springframework.test.context.ActiveProfiles;

import javax.sql.DataSource;
import java.util.Arrays;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.UUID;
import java.util.regex.Pattern;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;

@SpringBootTest
@ActiveProfiles("local")
@EnabledIfEnvironmentVariable(named = "ROUTEROAD_REPOSITORY_TESTS", matches = "true")
class FlywayV4PostgresTests {
    private record EnumColumn(String table, String column, Class<? extends Enum<?>> type) {
        String constraint() { return table + "_" + column + "_check"; }
    }

    private static final List<EnumColumn> COLUMNS = List.of(
            new EnumColumn("alert", "kind", AlertKind.class),
            new EnumColumn("alert", "scope", AlertScope.class),
            new EnumColumn("alert", "severity", AlertSeverity.class),
            new EnumColumn("alert", "status", AlertStatus.class),
            new EnumColumn("alert_order", "status", AlertOrderStatus.class),
            new EnumColumn("app_user", "role", AppUserRole.class),
            new EnumColumn("api_command", "status", ApiCommandStatus.class),
            new EnumColumn("planning_run", "algorithm", PlanningAlgorithm.class),
            new EnumColumn("route", "algorithm", PlanningAlgorithm.class));

    private static final List<String> TABLES = List.of("office", "courier", "service_order", "planning_run", "route",
            "route_stop", "assignment", "app_user", "business_event", "alert", "alert_order", "api_command", "scenario_state");

    @Autowired DataSource dataSource;
    @Autowired Flyway flyway;
    @Autowired JdbcTemplate jdbc;

    @Test
    void freshSchemaHasAllMigrationsAndFlywayIsIdempotent() {
        flyway.validate();
        assertThat(flyway.info().current().getVersion().getVersion()).isEqualTo("6");
        assertThat(flyway.info().pending()).isEmpty();
        var history = jdbc.queryForList("select * from flyway_schema_history order by installed_rank");
        assertThat(history).extracting(row -> row.get("version")).containsExactly("1", "2", "3", "4", "5", "6");
        assertThat(flyway.migrate().migrationsExecuted).isZero();
        assertThat(jdbc.queryForList("select * from flyway_schema_history order by installed_rank")).isEqualTo(history);
    }

    @Test
    void migratesPopulatedV3SchemaAndOnlyChangesEnumStorage() throws Exception {
        String schema = "enum_upgrade_" + UUID.randomUUID().toString().replace("-", "");
        try {
            var v3 = Flyway.configure().dataSource(dataSource).schemas(schema).target("3").load();
            assertThat(v3.migrate().migrationsExecuted).isEqualTo(3);
            try (var connection = dataSource.getConnection()) {
                connection.setSchema(schema);
                try {
                    ScriptUtils.executeSqlScript(connection, new ClassPathResource("enum-v3-fixture.sql"));
                    var isolated = new JdbcTemplate(new SingleConnectionDataSource(connection, true));
                    var originalData = snapshot(isolated, false);
                    var originalSchema = catalog(isolated);
                    var oldHistory = isolated.queryForList(
                            "select * from flyway_schema_history where version is not null order by installed_rank");

                    var v4 = Flyway.configure().dataSource(dataSource).schemas(schema).target("4").load();
                    assertThat(v4.migrate().migrationsExecuted).isEqualTo(1);
                    v4.validate();

                    assertThat(snapshot(isolated, true)).isEqualTo(originalData);
                    assertThat(isolated.queryForList("""
                            select * from flyway_schema_history where version in ('1','2','3') order by installed_rank
                            """)).isEqualTo(oldHistory);

                    var migratedSchema = catalog(isolated);
                    assertThat(migratedSchema.keySet()).isEqualTo(originalSchema.keySet());
                    assertThat(migratedSchema.keySet().stream()
                            .filter(key -> !migratedSchema.get(key).equals(originalSchema.get(key))).toList())
                            .containsExactlyInAnyOrder(
                                    "alert_kind_check", "alert_scope_check", "alert_severity_check", "alert_status_check",
                                    "alert_resolution_check", "alert_order_status_check", "alert_order_resolution_check",
                                    "app_user_role_check", "app_user_role_courier_check", "api_command_status_check",
                                    "planning_run_algorithm_check", "route_algorithm_check", "alert_pending_deadline_idx",
                                    "alert.status", "alert_order.status", "api_command.status");
                    assertThat(migratedSchema.get("alert_pending_deadline_idx")).contains("WHERE").contains("'OPEN'");
                    assertThat(isolated.queryForObject("""
                            select indisvalid from pg_index where indexrelid = 'alert_pending_deadline_idx'::regclass
                            """, Boolean.class)).isTrue();

                    assertEnumConstraints(isolated);
                    assertDefaultsAndDependentChecks(isolated);
                    assertThat(v4.migrate().migrationsExecuted).isZero();
                } finally {
                    connection.setSchema("public");
                }
            }
        } finally {
            jdbc.execute("drop schema if exists " + schema + " cascade");
        }
    }

    private static Map<String, Object> snapshot(JdbcTemplate jdbc, boolean migrated) {
        var data = new LinkedHashMap<String, Object>();
        for (String table : TABLES) {
            String row = "to_jsonb(t)";
            if (migrated) {
                // Сравниваем строки целиком, включая ключи и JSONB. При сравнении отменяем только ожидаемую смену регистра.
                for (var field : COLUMNS) {
                    if (field.table().equals(table)) {
                        row = "jsonb_set(" + row + ", '{" + field.column() + "}', to_jsonb(lower(t."
                                + field.column() + " collate \"C\")))";
                    }
                }
            }
            var rows = jdbc.queryForList("select (" + row + ")::text from " + table + " t order by 1", String.class);
            assertThat(rows).as(table).isNotEmpty();
            data.put(table, rows);
        }
        data.put("sequence", jdbc.queryForMap("select last_value, is_called from planning_run_plan_version_seq"));
        return data;
    }

    private static Map<String, String> catalog(JdbcTemplate jdbc) {
        var definitions = new LinkedHashMap<String, String>();
        jdbc.query("""
                select conname, pg_get_constraintdef(oid) || ':' || convalidated::text from pg_constraint
                where connamespace = current_schema()::regnamespace
                union all
                select indexname, indexdef from pg_indexes where schemaname = current_schema()
                union all
                select table_name || '.' || column_name, concat_ws(':', data_type, is_nullable,
                    character_maximum_length, column_default)
                from information_schema.columns where table_schema = current_schema()
                """, row -> { definitions.put(row.getString(1), row.getString(2)); });
        return definitions;
    }

    private static void assertEnumConstraints(JdbcTemplate jdbc) {
        for (var field : COLUMNS) {
            var names = Arrays.stream(field.type().getEnumConstants()).map(Enum::name).toList();
            assertThat(jdbc.queryForList("select distinct " + field.column() + " from " + field.table(), String.class))
                    .containsExactlyInAnyOrderElementsOf(names);
            var check = jdbc.queryForMap("""
                    select convalidated, pg_get_constraintdef(oid) as definition from pg_constraint
                    where conrelid = cast(? as regclass) and conname = ?
                    """, field.table(), field.constraint());
            assertThat(check.get("convalidated")).isEqualTo(true);
            var allowed = Pattern.compile("'([A-Z_]+)'").matcher(check.get("definition").toString())
                    .results().map(match -> match.group(1)).toList();
            assertThat(allowed).containsExactlyInAnyOrderElementsOf(names);

            // PostgreSQL может отклонить значение как по проверке enum, так и по зависимому ограничению.
            String dependent = switch (field.table() + "." + field.column()) {
                case "alert.status" -> "alert_resolution_check";
                case "alert_order.status" -> "alert_order_resolution_check";
                case "app_user.role" -> "app_user_role_courier_check";
                default -> field.constraint();
            };
            String update = "update " + field.table() + " set " + field.column() + " = ?";
            assertRejected(jdbc, update, "UNKNOWN", field.constraint(), dependent);
            assertRejected(jdbc, update, names.getFirst().toLowerCase(Locale.ROOT), field.constraint(), dependent);
        }
    }

    private static void assertDefaultsAndDependentChecks(JdbcTemplate jdbc) {
        assertThat(jdbc.queryForObject("""
                update alert set status = default where id = md5('open')::uuid returning status
                """, String.class)).isEqualTo("OPEN");
        assertThat(jdbc.queryForObject("""
                update alert_order set status = default where alert_id = md5('open')::uuid returning status
                """, String.class)).isEqualTo("PENDING");
        assertThat(jdbc.queryForObject("""
                update api_command set status = default where id = md5('failed')::uuid returning status
                """, String.class)).isEqualTo("PENDING");
        assertRejected(jdbc, "update alert set status = ? where id = md5('open')::uuid",
                "RESOLVED", "alert_resolution_check");
        assertRejected(jdbc, "update alert_order set status = ? where alert_id = md5('open')::uuid",
                "RESOLVED", "alert_order_resolution_check");
        assertRejected(jdbc, "update app_user set role = ? where courier_id is null",
                "REPRESENTATIVE", "app_user_role_courier_check");
    }

    private static void assertRejected(JdbcTemplate jdbc, String update, String value, String... constraints) {
        assertThatThrownBy(() -> jdbc.update(update, value))
                .isInstanceOf(DataIntegrityViolationException.class)
                .rootCause().isInstanceOfSatisfying(PSQLException.class, error -> {
                    assertThat(error.getSQLState()).isEqualTo("23514");
                    assertThat(constraints).contains(error.getServerErrorMessage().getConstraint());
                });
    }
}
