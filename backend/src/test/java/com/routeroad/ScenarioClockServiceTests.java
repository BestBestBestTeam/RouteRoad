package com.routeroad;

import com.routeroad.scenario.application.interfaces.ScenarioMutationGuard;
import com.routeroad.scenario.application.reader.ScenarioReader;
import com.routeroad.scenario.application.service.*;
import com.routeroad.scenario.infrastructure.entity.ScenarioStateEntity;
import com.routeroad.scenario.infrastructure.repository.ScenarioStateRepository;
import com.routeroad.shared.domain.AppUserRole;
import com.routeroad.shared.infrastructure.entity.AppUserEntity;
import com.routeroad.shared.infrastructure.repository.AppUserRepository;
import java.time.*;
import java.util.*;
import org.junit.jupiter.api.Test;
import static org.assertj.core.api.Assertions.*;
import static org.mockito.Mockito.*;

class ScenarioClockServiceTests {
    @Test void reanchoringIsContinuousAndSurvivesRebuildingTheClockQuery() {
        var scenario=UUID.randomUUID();var actor=UUID.randomUUID();
        var model=Instant.parse("2026-12-20T02:00:00Z");
        var real=Instant.parse("2026-12-20T00:00:00Z");
        var time=new MutableClock(real);
        var state=new ScenarioStateEntity(scenario,null,Map.of("algorithm","greedy"),
                LocalDate.of(2026,12,20),model,real,0d,1L);
        var states=mock(ScenarioStateRepository.class);when(states.findById(scenario)).thenReturn(Optional.of(state));
        var users=mock(AppUserRepository.class);when(users.findById(actor)).thenReturn(Optional.of(
                new AppUserEntity(actor,"dispatcher","unused","Диспетчер",AppUserRole.DISPATCHER,null)));
        ScenarioReader reader=()->Optional.of(new ScenarioReader.Scenario(state.getScenarioId(),state.getServiceDate(),
                state.getModelAnchorAt(),state.getRealAnchorAt(),state.getSpeed(),state.getRevision(),state.getConfig()));
        var service=new ScenarioClockService(mock(ScenarioMutationGuard.class),new ScenarioClockQuery(reader,time),states,users,time);
        time.at=real.plusSeconds(100);
        assertThat(service.changeSpeed(actor,scenario,2).now()).isEqualTo(model);
        time.at=time.at.plusSeconds(5);
        assertThat(service.changeSpeed(actor,scenario,4).now()).isEqualTo(model.plusSeconds(10));
        time.at=time.at.plusSeconds(3);
        assertThat(service.changeSpeed(actor,scenario,0).now()).isEqualTo(model.plusSeconds(22));
        time.at=time.at.plusSeconds(1000);
        assertThat(new ScenarioClockQuery(reader,time).get(null).orElseThrow().clock().now()).isEqualTo(model.plusSeconds(22));
        assertThat(state.getRevision()).isEqualTo(4);
        assertThat(service.changeSpeed(actor,scenario,0).revision()).isEqualTo(4);
    }

    private static class MutableClock extends java.time.Clock {
        Instant at;
        MutableClock(Instant at) {this.at=at;}
        @Override public ZoneId getZone(){return ZoneOffset.UTC;}
        @Override public java.time.Clock withZone(ZoneId zone){return this;}
        @Override public Instant instant(){return at;}
    }
}
