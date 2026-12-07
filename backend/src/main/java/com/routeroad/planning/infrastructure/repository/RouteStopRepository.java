package com.routeroad.planning.infrastructure.repository;

import com.routeroad.planning.infrastructure.entity.RouteStopEntity;
import com.routeroad.planning.infrastructure.entity.RouteStopId;
import java.util.List;
import java.util.Optional;
import java.util.UUID;
import org.springframework.data.repository.Repository;

/** Читает записанные Python остановки в порядке маршрута. Операций записи в репозитории нет. */
public interface RouteStopRepository extends Repository<RouteStopEntity, RouteStopId> {

    Optional<RouteStopEntity> findById(RouteStopId id);

    List<RouteStopEntity> findById_RouteIdInOrderById_RouteIdAscId_SequenceAsc(
            java.util.Collection<UUID> routeIds);

    List<RouteStopEntity> findById_RouteIdOrderById_SequenceAsc(UUID routeId);
}
