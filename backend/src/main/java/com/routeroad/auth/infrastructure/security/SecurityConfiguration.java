package com.routeroad.auth.infrastructure.security;

import jakarta.servlet.DispatcherType;
import java.util.Arrays;
import java.util.Set;
import java.util.stream.Collectors;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.boot.autoconfigure.condition.ConditionalOnWebApplication;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;
import org.springframework.security.config.annotation.web.builders.HttpSecurity;
import org.springframework.security.config.annotation.web.configurers.AbstractHttpConfigurer;
import org.springframework.security.web.SecurityFilterChain;
import org.springframework.security.web.context.SecurityContextRepository;
import org.springframework.security.web.csrf.CsrfFilter;
import org.springframework.security.web.csrf.HttpSessionCsrfTokenRepository;

@Configuration(proxyBeanMethods = false)
@ConditionalOnWebApplication(type = ConditionalOnWebApplication.Type.SERVLET)
public class SecurityConfiguration {
    @Bean
    SecurityFilterChain securityFilterChain(
            HttpSecurity http,
            SecurityContextRepository contexts,
            HttpSessionCsrfTokenRepository tokens,
            JsonSecurityErrors errors,
            com.routeroad.shared.infrastructure.repository.AppUserRepository users,
            @Value("${routeroad.security.allowed-origins:}") String allowedOrigins)
            throws Exception {
        Set<String> origins =
                Arrays.stream(allowedOrigins.split(","))
                        .map(String::strip)
                        .filter(value -> !value.isEmpty())
                        .collect(Collectors.toUnmodifiableSet());
        http.formLogin(AbstractHttpConfigurer::disable)
                .httpBasic(AbstractHttpConfigurer::disable)
                .requestCache(AbstractHttpConfigurer::disable)
                .securityContext(config -> config.securityContextRepository(contexts))
                .csrf(config -> config.csrfTokenRepository(tokens))
                .authorizeHttpRequests(
                        config ->
                                config.dispatcherTypeMatchers(DispatcherType.ERROR)
                                        .permitAll()
                                        .requestMatchers("/api/health", "/api/auth/login")
                                        .permitAll()
                                        .requestMatchers(
                                                "/api/auth/register",
                                                "/api/demo/scenarios",
                                                "/api/demo/reset",
                                                "/api/planning-jobs",
                                                "/api/workday",
                                                "/api/workday/map",
                                                "/api/alerts",
                                                "/api/history",
                                                "/api/orders",
                                                "/api/couriers")
                                        .hasRole("DISPATCHER")
                                        .requestMatchers(
                                                org.springframework.http.HttpMethod.GET,
                                                "/api/orders/*",
                                                "/api/couriers/*/schedule")
                                        .hasAnyRole("DISPATCHER", "REPRESENTATIVE")
                                        .requestMatchers(
                                                org.springframework.http.HttpMethod.POST,
                                                "/api/sync",
                                                "/api/orders/*/status",
                                                "/api/orders/*/delay",
                                                "/api/orders/*/refusal",
                                                "/api/couriers/*/position",
                                                "/api/couriers/*/refusal")
                                        .hasRole("REPRESENTATIVE")
                                        .requestMatchers(
                                                org.springframework.http.HttpMethod.POST,
                                                "/api/orders/*/reassignment")
                                        .hasRole("DISPATCHER")
                                        .anyRequest()
                                        .authenticated())
                .exceptionHandling(
                        config ->
                                config.authenticationEntryPoint(
                                                (request, response, exception) -> {
                                                    // Заранее выдаём CSRF-токен сессии, поскольку
                                                    // запрос входа тоже защищён.
                                                    if ("GET".equals(request.getMethod())
                                                            && (request.getContextPath()
                                                                            + "/api/me")
                                                                    .equals(
                                                                            request
                                                                                    .getRequestURI())) {
                                                        response.setHeader(
                                                                "X-CSRF-Token",
                                                                SessionAuthentication.token(
                                                                        request));
                                                    }
                                                    errors.write(
                                                            response,
                                                            401,
                                                            "UNAUTHENTICATED",
                                                            "Требуется вход в систему");
                                                })
                                        .accessDeniedHandler(
                                                (request, response, exception) ->
                                                        errors.write(
                                                                response,
                                                                403,
                                                                exception
                                                                                instanceof
                                                                                org.springframework
                                                                                        .security
                                                                                        .web.csrf
                                                                                        .CsrfException
                                                                        ? "INVALID_CSRF"
                                                                        : "FORBIDDEN",
                                                                "Доступ запрещён")))
                .logout(
                        config ->
                                config.logoutUrl("/api/auth/logout")
                                        .deleteCookies("JSESSIONID")
                                        // Выход обрабатывается до проверки доступа, поэтому одного
                                        // корректного CSRF-токена для ответа 204 недостаточно.
                                        .logoutSuccessHandler(
                                                (request, response, authentication) -> {
                                                    if (authentication != null
                                                            && authentication.isAuthenticated()
                                                            && !(authentication
                                                                    instanceof
                                                                    org.springframework.security
                                                                            .authentication
                                                                            .AnonymousAuthenticationToken)) {
                                                        response.setStatus(204);
                                                    } else {
                                                        errors.write(
                                                                response,
                                                                401,
                                                                "UNAUTHENTICATED",
                                                                "Требуется вход в систему");
                                                    }
                                                }))
                .addFilterBefore(new LoginOriginFilter(origins, errors), CsrfFilter.class)
                .addFilterAfter(
                        new CurrentAccountFilter(users, contexts, errors),
                        org.springframework.security.web.context.SecurityContextHolderFilter.class);
        return http.build();
    }
}
