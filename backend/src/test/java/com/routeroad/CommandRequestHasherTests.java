package com.routeroad;

import com.routeroad.shared.application.CommandRequestHasher;
import com.routeroad.shared.domain.LogicalCommand;
import org.junit.jupiter.api.Test;
import tools.jackson.databind.json.JsonMapper;
import java.time.*;
import java.util.*;
import static org.assertj.core.api.Assertions.*;

class CommandRequestHasherTests {
    private final CommandRequestHasher hasher=new CommandRequestHasher(JsonMapper.builder().build());
    private final UUID scenario=UUID.randomUUID();
    private String hash(Map<String,Object> parameters) {return hasher.hash(hasher.logical(new LogicalCommand("ORDER_STATUS",scenario,null,parameters)));}
    @Test void objectKeyOrderAndPreviousActionNullAreCanonical() {
        var first=new LinkedHashMap<String,Object>();first.put("z",2);first.put("base_version",9007199254740993L);
        var second=new LinkedHashMap<String,Object>();second.put("previous_action_id",null);second.put("base_version",9007199254740993L);second.put("z",2);
        assertThat(hash(first)).isEqualTo(hash(second)).hasSize(64);
        assertThat(hasher.logical(new LogicalCommand("ORDER_STATUS",scenario,null,first)).toString()).contains("9007199254740993");
    }
    @Test void timestampsAreInstantsAndUuidsAreNormalized() {
        assertThat(hash(Map.of("at",Instant.parse("2026-11-09T01:00:00Z"),"id",scenario)))
                .isEqualTo(hash(Map.of("at",OffsetDateTime.parse("2026-11-09T08:00:00+07:00"),"id",scenario)));
    }
    @Test void arraysKeepBusinessOrderAndPreviousActionChangesContent() {
        assertThat(hash(Map.of("ids",List.of(1,2)))).isNotEqualTo(hash(Map.of("ids",List.of(2,1))));
        assertThat(hash(Map.of())).isNotEqualTo(hash(Map.of("previous_action_id",UUID.randomUUID())));
    }
    @Test void generationAndTargetAndTypeAndFormatVersionAreIncluded() {
        var input=new LogicalCommand("SCENARIO_RESET",scenario,null,Map.of());var original=hasher.hash(hasher.logical(input));
        for(var changed:List.of(new LogicalCommand("SCENARIO_RESET",UUID.randomUUID(),null,Map.of()),new LogicalCommand("OTHER",scenario,null,Map.of()),
                new LogicalCommand("SCENARIO_RESET",scenario,UUID.randomUUID(),Map.of()),new LogicalCommand(2,"SCENARIO_RESET",scenario,null,Map.of())))
            assertThat(hasher.hash(hasher.logical(changed))).isNotEqualTo(original);
    }
    @Test void nonFiniteAndUnrecognizedLogicalParametersAreRejected() {
        assertThatThrownBy(()->hash(Map.of("lat",Double.NaN))).isInstanceOf(IllegalArgumentException.class);
        assertThatThrownBy(()->hash(Map.of("value",new Object()))).isInstanceOf(IllegalArgumentException.class);
    }
}
