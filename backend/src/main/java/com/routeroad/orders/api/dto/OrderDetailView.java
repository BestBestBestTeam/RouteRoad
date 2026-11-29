package com.routeroad.orders.api.dto;

import com.routeroad.execution.api.dto.AlertView;
import com.routeroad.shared.api.dto.Clock;
import java.util.List;

public record OrderDetailView(OrderView order, List<AlertView> alerts, Clock clock) {}
