package com.routeroad.auth.infrastructure.security;

import com.routeroad.shared.domain.AppUserRole;
import com.routeroad.shared.infrastructure.repository.AppUserRepository;
import jakarta.servlet.FilterChain;
import jakarta.servlet.ServletException;
import jakarta.servlet.http.HttpServletRequest;
import jakarta.servlet.http.HttpServletResponse;
import java.io.IOException;
import org.springframework.security.authentication.UsernamePasswordAuthenticationToken;
import org.springframework.security.core.context.SecurityContextHolder;
import org.springframework.security.web.context.SecurityContextRepository;
import org.springframework.web.filter.OncePerRequestFilter;

/** Отзывает полномочия сохранённой сессии после деактивации, не затрагивая сессии диспетчеров. */
public final class CurrentAccountFilter extends OncePerRequestFilter {
    private final AppUserRepository users;
    private final SecurityContextRepository contexts;
    private final JsonSecurityErrors errors;

    public CurrentAccountFilter(
            AppUserRepository users,
            SecurityContextRepository contexts,
            JsonSecurityErrors errors) {
        this.users = users;
        this.contexts = contexts;
        this.errors = errors;
    }

    @Override
    protected boolean shouldNotFilter(HttpServletRequest request) {
        return request.getRequestURI().equals(request.getContextPath() + "/api/health");
    }

    @Override
    protected void doFilterInternal(
            HttpServletRequest request, HttpServletResponse response, FilterChain chain)
            throws ServletException, IOException {
        var authentication = SecurityContextHolder.getContext().getAuthentication();
        if (authentication != null && authentication.isAuthenticated()) {
            com.routeroad.shared.infrastructure.entity.AppUserEntity user;
            try {
                user = users.findByLogin(authentication.getName()).orElse(null);
            } catch (RuntimeException unavailable) {
                errors.write(response, 500, "INTERNAL_ERROR", "Внутренняя ошибка сервера");
                return;
            }
            boolean valid =
                    authentication.getPrincipal() instanceof AccountPrincipal principal
                            && user != null
                            && principal.accountId().equals(user.getId())
                            && user.isEnabled()
                            && (user.getRole() == AppUserRole.DISPATCHER
                                    ? user.getCourierId() == null
                                    : user.getCourierId() != null);
            if (!valid) {
                SecurityContextHolder.clearContext();
                var session = request.getSession(false);
                if (session != null) {
                    session.invalidate();
                }
                if (!request.getRequestURI().equals(request.getContextPath() + "/api/health")
                        && !request.getRequestURI()
                                .equals(request.getContextPath() + "/api/auth/login")) {
                    errors.write(response, 401, "UNAUTHENTICATED", "Требуется вход в систему");
                    return;
                }
            } else {
                var principal = new AccountPrincipal(user);
                principal.eraseCredentials();
                var fresh =
                        UsernamePasswordAuthenticationToken.authenticated(
                                principal, null, principal.getAuthorities());
                fresh.setDetails(authentication.getDetails());
                var context = SecurityContextHolder.createEmptyContext();
                context.setAuthentication(fresh);
                SecurityContextHolder.setContext(context);
                contexts.saveContext(context, request, response);
            }
        }
        chain.doFilter(request, response);
    }
}
