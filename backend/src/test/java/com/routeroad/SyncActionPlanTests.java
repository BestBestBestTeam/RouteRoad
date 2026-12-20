package com.routeroad;

import com.routeroad.execution.api.dto.SyncAction;
import com.routeroad.execution.application.service.SyncActionPlan;
import com.routeroad.orders.domain.ServiceOrderStatus;
import java.time.Instant;
import java.util.*;
import org.junit.jupiter.api.Test;
import static org.assertj.core.api.Assertions.*;

class SyncActionPlanTests {
    private final UUID order=UUID.randomUUID();
    private SyncAction action(UUID id,UUID previous) {
        return new SyncAction(id,order,ServiceOrderStatus.EN_ROUTE,Instant.EPOCH,"5",previous,null);
    }
    @Test void dependenciesAreProcessedBeforeChildrenWithoutSortingByTime() {
        var a=UUID.randomUUID();var b=UUID.randomUUID();var c=UUID.randomUUID();
        var plan=SyncActionPlan.of(List.of(action(c,b),action(b,a),action(a,null)));
        assertThat(plan.ordered()).extracting(SyncAction::clientActionId).containsExactly(a,b,c);
        assertThat(plan.cycles()).isEmpty();
    }
    @Test void cycleIsDistinguishedFromItsDependentChild() {
        var a=UUID.randomUUID();var b=UUID.randomUUID();var c=UUID.randomUUID();
        var plan=SyncActionPlan.of(List.of(action(c,b),action(b,a),action(a,b)));
        assertThat(plan.cycles()).containsExactlyInAnyOrder(a,b);
        assertThat(plan.ordered()).hasSize(3);
    }
    @Test void newlyAvailableChildrenKeepPacketPriority() {
        var a=UUID.randomUUID();var b=UUID.randomUUID();var c=UUID.randomUUID();var d=UUID.randomUUID();
        var plan=SyncActionPlan.of(List.of(action(b,a),action(a,null),action(c,a),action(d,null)));
        assertThat(plan.ordered()).extracting(SyncAction::clientActionId).containsExactly(a,b,c,d);
    }
    @Test void duplicateIdsMustHaveIdenticalContent() {
        var id=UUID.randomUUID();var a=action(id,null);
        assertThat(SyncActionPlan.of(List.of(a,a)).ordered()).containsExactly(a);
        assertThatThrownBy(()->SyncActionPlan.of(List.of(a,action(id,id))))
                .isInstanceOf(com.routeroad.shared.application.exception.CommandException.class);
    }
    @Test void largeChainDoesNotUseRecursiveTraversal() {
        var actions=new ArrayList<SyncAction>();UUID previous=null;
        for(int i=0;i<10000;i++){var id=UUID.randomUUID();actions.add(action(id,previous));previous=id;}
        Collections.reverse(actions);
        assertThat(SyncActionPlan.of(actions).ordered()).hasSize(10000);
    }
}
