package com.routeroad.planning.infrastructure.repository;

import com.routeroad.planning.infrastructure.entity.RouteEntity;
import com.routeroad.planning.infrastructure.sql.ConfirmedRouteSql;
import java.time.LocalDate;
import java.util.List;
import java.util.Optional;
import java.util.UUID;
import org.springframework.data.jpa.repository.Modifying;
import org.springframework.data.jpa.repository.Query;
import org.springframework.data.repository.Repository;
import org.springframework.data.repository.query.Param;

/** Читает маршруты, записанные Python. Java может обновить только флаг активации. */
public interface RouteRepository extends Repository<RouteEntity, UUID> {

    /** Вызывается только проверенным первоначальным планом под сценарным барьером. */
    @Modifying(flushAutomatically = true)
    @Query(
            "update RouteEntity r set r.active = true where r.planningRun.planVersion = :version and r.active = false")
    int activateInitialPlan(@Param("version") Long version);

    Optional<RouteEntity> findById(UUID id);

    Optional<RouteEntity> findByCourierIdAndPlanDateAndActiveTrue(
            UUID courierId, LocalDate planDate);

    List<RouteEntity> findByPlanDateAndActiveTrue(LocalDate planDate);

    List<RouteEntity> findByPlanningRun_PlanVersion(Long planVersion);

    @Query(value = ConfirmedRouteSql.EXISTS, nativeQuery = true)
    boolean existsConfirmedActiveByPlanDate(@Param("date") LocalDate date);

    @Query(value = ConfirmedRouteSql.ONE, nativeQuery = true)
    Optional<RouteEntity> findConfirmedActive(
            @Param("courierId") UUID courierId, @Param("date") LocalDate date);

    @Query(value = ConfirmedRouteSql.ALL, nativeQuery = true)
    List<RouteEntity> findAllConfirmedActive(@Param("date") LocalDate date);

    /**
     * Требует транзакцию вызывающего кода. После массового обновления очищает контекст
     * персистентности, чтобы ранее загруженный маршрут не использовался со старым флагом активации.
     */
    @Modifying(flushAutomatically = true, clearAutomatically = true)
    @Query("update RouteEntity r set r.active = :active where r.id = :id")
    int setActive(@Param("id") UUID id, @Param("active") boolean active);
}
