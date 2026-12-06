package com.routeroad.simulation.infrastructure.repository;

import com.routeroad.simulation.application.interfaces.*;
import com.routeroad.simulation.infrastructure.entity.ScenarioStateEntity;
import jakarta.persistence.EntityManager;
import org.springframework.context.annotation.Profile;
import org.springframework.stereotype.Component;
import org.springframework.transaction.annotation.*;
import java.time.*;
import java.util.*;

@Component
@Profile("!context-smoke")
@Transactional(propagation=Propagation.MANDATORY)
public class JpaScenarioWriter implements ScenarioWriter {
    private final EntityManager entities;
    private final ScenarioMutationGuard guard;
    public JpaScenarioWriter(EntityManager entities,ScenarioMutationGuard guard) {this.entities=entities;this.guard=guard;}
    @Override public boolean loaded(UUID generation) {
        guard.requireHeld();var state=entities.find(ScenarioStateEntity.class,generation);
        return state!=null && state.getSeed()!=null;
    }
    @Override public boolean hasAnySubjectData() {
        return hasSubjectData() || (Boolean)entities.createNativeQuery("select exists(select 1 from business_event union all select 1 from api_command)").getSingleResult();
    }
    @Override public boolean hasSubjectData() {
        guard.requireHeld();
        return (Boolean)entities.createNativeQuery("""
                select exists(select 1 from office union all select 1 from courier union all select 1 from service_order
                    union all select 1 from planning_run union all select 1 from route union all select 1 from route_stop
                    union all select 1 from assignment union all select 1 from alert union all select 1 from alert_order
                    union all select 1 from business_event where type<>'SCENARIO_RESET')
                """).getSingleResult();
    }
    @Override public void load(UUID generation,GeneratedScenario scenario,Instant modelAt,Instant realAt,double speed,String initialAlgorithm) {
        guard.requireHeld();
        if(!Set.of("greedy","ortools").contains(initialAlgorithm))throw new IllegalArgumentException("Invalid initial algorithm");
        for(var o:scenario.offices())entities.persist(new com.routeroad.offices.infrastructure.entity.OfficeEntity(o.id(),o.name(),o.address(),o.lat(),o.lon()));
        for(var c:scenario.couriers())entities.persist(new com.routeroad.couriers.infrastructure.entity.CourierEntity(c.id(),c.name(),c.officeId(),
                c.shiftStart(),c.shiftEnd(),c.position()==null?null:c.position().lat(),c.position()==null?null:c.position().lon(),
                c.position()==null?null:c.position().at(),c.available()));
        entities.flush();
        int number=0;
        for(var o:scenario.orders().stream().sorted(Comparator.comparing(v->v.id().toString())).toList()) {
            String publicNumber="RR-"+scenario.date().format(java.time.format.DateTimeFormatter.BASIC_ISO_DATE)+"-"+String.format(java.util.Locale.ROOT,"%06d",++number);
            // No managed ServiceOrderEntity is created here: Hibernate's initial @Version=0 must not override contract version 1.
            entities.createNativeQuery("""
                    insert into service_order(id,number,client_name,address,district,product,lat,lon,window_from,window_to,
                        service_duration_s,status,service_date,version)
                    values(:id,:number,:client,:address,:district,:product,:lat,:lon,:wf,:wt,:duration,'NEW',:date,1)
                    """).setParameter("id",o.id()).setParameter("number",publicNumber).setParameter("client",o.clientName())
                    .setParameter("address",o.address()).setParameter("district",o.district()).setParameter("product",o.product())
                    .setParameter("lat",o.lat()).setParameter("lon",o.lon()).setParameter("wf",o.windowFrom()).setParameter("wt",o.windowTo())
                    .setParameter("duration",o.serviceDurationS()).setParameter("date",o.serviceDate()).executeUpdate();
        }
        var state=entities.find(ScenarioStateEntity.class,generation);
        if(state==null)throw new IllegalStateException("Generation disappeared");
        var config=ScenarioGeneratorConfig.normalizeNumbers(scenario.config());
        // Scenario settings aggregate validated generation parameters and separate Java-owned planning metadata.
        config.put("algorithm",initialAlgorithm);
        state.load(scenario.seed(),config,scenario.date(),modelAt,realAt,speed);entities.flush();
    }

    @Override public void clearSubjectData() {
        guard.requireHeld();entities.flush();entities.clear();
        // All dependencies are explicit FK without ON DELETE CASCADE. Only the active scenario data set is removed.
        for(String table:List.of("alert_order","alert","business_event","assignment","route_stop","route","planning_run","service_order"))
            entities.createNativeQuery("delete from "+table).executeUpdate();
        entities.createNativeQuery("update app_user set enabled=false,courier_id=null where role='REPRESENTATIVE'").executeUpdate();
        entities.createNativeQuery("delete from courier").executeUpdate();
        entities.createNativeQuery("delete from office").executeUpdate();
        entities.clear();
    }
    @Override public void replaceEmpty(UUID oldGeneration,UUID newGeneration,LocalDate date,Instant modelAt,Instant realAt,long revision) {
        guard.requireHeld();entities.flush();entities.clear();
        int deleted=entities.createNativeQuery("delete from scenario_state where scenario_id=:id").setParameter("id",oldGeneration).executeUpdate();
        if(deleted!=1)throw new IllegalStateException("Generation disappeared");
        createEmpty(newGeneration,date,modelAt,realAt,revision);
    }

    @Override public void createEmpty(UUID id,LocalDate date,Instant modelAt,Instant realAt,long revision) {
        guard.requireHeld();
        entities.persist(new ScenarioStateEntity(id,null,Map.of("algorithm","greedy"),date,modelAt,realAt,0d,revision));
        entities.flush();
    }
}
