package com.routeroad.scenario.infrastructure.repository;

import com.routeroad.couriers.infrastructure.entity.CourierEntity;
import com.routeroad.offices.infrastructure.entity.OfficeEntity;
import com.routeroad.scenario.application.interfaces.*;
import com.routeroad.scenario.infrastructure.entity.ScenarioStateEntity;
import jakarta.persistence.EntityManager;
import java.time.*;
import java.time.format.DateTimeFormatter;
import java.util.*;
import org.springframework.context.annotation.Profile;
import org.springframework.stereotype.Component;
import org.springframework.transaction.annotation.*;

@Component
@Profile("!context-smoke")
@Transactional(propagation = Propagation.MANDATORY)
public class JpaScenarioWriter implements ScenarioWriter {
    private final EntityManager entities;
    private final ScenarioMutationGuard guard;

    public JpaScenarioWriter(EntityManager entities, ScenarioMutationGuard guard) {
        this.entities = entities;
        this.guard = guard;
    }

    @Override
    public boolean loaded(UUID generation) {
        guard.requireHeld();
        var state = entities.find(ScenarioStateEntity.class, generation);
        return state != null && state.getSeed() != null;
    }

    @Override
    public boolean hasAnySubjectData() {
        return hasSubjectData()
                || (Boolean)
                        entities.createNativeQuery(
                                        "select exists(select 1 from business_event union all select 1 from api_command)")
                                .getSingleResult();
    }

    @Override
    public boolean hasSubjectData() {
        guard.requireHeld();
        return (Boolean)
                entities.createNativeQuery(
                                """
                select exists(select 1 from office union all select 1 from courier union all select 1 from service_order
                    union all select 1 from planning_run union all select 1 from route union all select 1 from route_stop
                    union all select 1 from assignment union all select 1 from alert union all select 1 from alert_order
                    union all select 1 from business_event where type<>'SCENARIO_RESET')
                """)
                        .getSingleResult();
    }

    @Override
    public void load(
            UUID generation,
            GeneratedScenario scenario,
            Instant modelAt,
            Instant realAt,
            double speed,
            String initialAlgorithm) {
        guard.requireHeld();
        if (!Set.of("greedy", "ortools").contains(initialAlgorithm)) {
            throw new IllegalArgumentException("Invalid initial algorithm");
        }
        for (var office : scenario.offices()) {
            entities.persist(
                    new OfficeEntity(
                            office.id(),
                            office.name(),
                            office.address(),
                            office.lat(),
                            office.lon()));
        }
        for (var courier : scenario.couriers()) {
            var position = courier.position();
            entities.persist(
                    new CourierEntity(
                            courier.id(),
                            courier.name(),
                            courier.officeId(),
                            courier.shiftStart(),
                            courier.shiftEnd(),
                            position == null ? null : position.lat(),
                            position == null ? null : position.lon(),
                            position == null ? null : position.at(),
                            courier.available()));
        }
        entities.flush();

        int number = 0;
        String datePrefix = "RR-" + scenario.date().format(DateTimeFormatter.BASIC_ISO_DATE) + "-";
        for (var order :
                scenario.orders().stream()
                        .sorted(Comparator.comparing(value -> value.id().toString()))
                        .toList()) {
            String publicNumber = datePrefix + String.format(Locale.ROOT, "%06d", ++number);
            // SQL сохраняет начальную версию 1. При создании JPA-сущности Hibernate присвоил бы 0.
            entities.createNativeQuery(
                            """
                    insert into service_order(id,number,client_name,address,district,product,lat,lon,window_from,window_to,
                        service_duration_s,status,service_date,version)
                    values(:id,:number,:client,:address,:district,:product,:lat,:lon,:wf,:wt,:duration,'NEW',:date,1)
                    """)
                    .setParameter("id", order.id())
                    .setParameter("number", publicNumber)
                    .setParameter("client", order.clientName())
                    .setParameter("address", order.address())
                    .setParameter("district", order.district())
                    .setParameter("product", order.product())
                    .setParameter("lat", order.lat())
                    .setParameter("lon", order.lon())
                    .setParameter("wf", order.windowFrom())
                    .setParameter("wt", order.windowTo())
                    .setParameter("duration", order.serviceDurationS())
                    .setParameter("date", order.serviceDate())
                    .executeUpdate();
        }
        var state = entities.find(ScenarioStateEntity.class, generation);
        if (state == null) {
            throw new IllegalStateException("Generation disappeared");
        }
        var config = ScenarioGeneratorConfig.normalizeNumbers(scenario.config());
        // Алгоритм выбирает Java. В сценарии он хранится рядом с проверенной конфигурацией
        // генерации.
        config.put("algorithm", initialAlgorithm);
        state.load(scenario.seed(), config, scenario.date(), modelAt, realAt, speed);
        entities.flush();
    }

    @Override
    public void clearSubjectData(UUID generation) {
        guard.requireHeld();
        entities.flush();
        entities.clear();
        // Внешние ключи требуют удалить ссылки на заявки и авторов перед самими записями.
        for (String table :
                List.of(
                        "alert_order",
                        "alert",
                        "business_event",
                        "assignment",
                        "route_stop",
                        "route",
                        "planning_run",
                        "service_order")) {
            entities.createNativeQuery("delete from " + table).executeUpdate();
        }
        entities.createNativeQuery(
                        """
                delete from api_command
                where (scenario_id = :generation and type not in ('SCENARIO_LOAD', 'SCENARIO_RESET', 'INITIAL_PLANNING'))
                    or actor_id in (select id from app_user where role = 'REPRESENTATIVE')
                """)
                .setParameter("generation", generation)
                .executeUpdate();
        entities.createNativeQuery("delete from app_user where role = 'REPRESENTATIVE'")
                .executeUpdate();
        entities.createNativeQuery("delete from courier").executeUpdate();
        entities.createNativeQuery("delete from office").executeUpdate();
        entities.clear();
    }

    @Override
    public void replaceEmpty(
            UUID oldGeneration,
            UUID newGeneration,
            LocalDate date,
            Instant modelAt,
            Instant realAt,
            long revision) {
        guard.requireHeld();
        entities.flush();
        entities.clear();
        int deleted =
                entities.createNativeQuery("delete from scenario_state where scenario_id = :id")
                        .setParameter("id", oldGeneration)
                        .executeUpdate();
        if (deleted != 1) {
            throw new IllegalStateException("Generation disappeared");
        }
        createEmpty(newGeneration, date, modelAt, realAt, revision);
    }

    @Override
    public void createEmpty(
            UUID id, LocalDate date, Instant modelAt, Instant realAt, long revision) {
        guard.requireHeld();
        entities.persist(
                new ScenarioStateEntity(
                        id,
                        null,
                        Map.of("algorithm", "greedy"),
                        date,
                        modelAt,
                        realAt,
                        0d,
                        revision));
        entities.flush();
    }
}
