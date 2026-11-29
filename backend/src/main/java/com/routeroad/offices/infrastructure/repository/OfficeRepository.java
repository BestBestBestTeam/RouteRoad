package com.routeroad.offices.infrastructure.repository;

import com.routeroad.offices.infrastructure.entity.OfficeEntity;
import org.springframework.data.jpa.repository.JpaRepository;

import java.util.UUID;

public interface OfficeRepository extends JpaRepository<OfficeEntity, UUID> {
}
