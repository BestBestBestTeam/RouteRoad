package com.routeroad.planning.infrastructure.repository;

import com.routeroad.planning.infrastructure.entity.AssignmentEntity;
import com.routeroad.planning.infrastructure.entity.AssignmentId;
import java.util.List;
import java.util.Optional;
import java.util.UUID;
import org.springframework.data.domain.Page;
import org.springframework.data.domain.Pageable;
import org.springframework.data.repository.Repository;

/** Читает сохранённые Python решения по назначениям. Операций записи в репозитории нет. */
public interface AssignmentRepository extends Repository<AssignmentEntity, AssignmentId> {

    @org.springframework.data.jpa.repository.Query(
            value =
                    """
            select exists(select 1 from assignment a join business_event e on e.courier_id=a.courier_id
                where a.plan_version=:version and
                ((e.type='ORDER_REFUSED' and e.order_id=a.order_id)
                    or (e.type='COURIER_REFUSED' and e.service_date=:date)))
            """,
            nativeQuery = true)
    boolean existsRefusedAssignment(
            @org.springframework.data.repository.query.Param("version") Long version,
            @org.springframework.data.repository.query.Param("date") java.time.LocalDate date);

    Optional<AssignmentEntity> findById(AssignmentId id);

    Page<AssignmentEntity> findById_OrderIdOrderById_PlanVersionDesc(
            UUID orderId, Pageable pageable);

    List<AssignmentEntity> findById_PlanVersion(Long planVersion);
}
