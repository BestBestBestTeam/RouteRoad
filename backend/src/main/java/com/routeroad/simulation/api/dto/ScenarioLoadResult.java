package com.routeroad.simulation.api.dto;

import com.fasterxml.jackson.annotation.JsonProperty;
public record ScenarioLoadResult(int seed,@JsonProperty("orders_count") int ordersCount,
                                 @JsonProperty("couriers_count") int couriersCount) {}
