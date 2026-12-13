package com.laioffer.onlineorder.service;

import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.ArgumentMatchers.*;
import static org.mockito.Mockito.*;
import org.junit.jupiter.api.Test;
import org.springframework.dao.DataAccessResourceFailureException;
import org.springframework.jdbc.core.JdbcTemplate;

class AnalyticsEventServiceTests {
    @Test void analyticalSessionKeyIsStableAndDoesNotContainAuthenticationCookie() {
        String key=AnalyticsEventService.sessionKey("sensitive-cookie");
        assertEquals(64,key.length());
        assertEquals(key,AnalyticsEventService.sessionKey("sensitive-cookie"));
        assertNotEquals(key,AnalyticsEventService.sessionKey("new-session"));
        assertFalse(key.contains("sensitive-cookie"));
    }
    @Test void rejectsUnsupportedEventsAndCompletionWithoutOrder() {
        JdbcTemplate jdbc=mock(JdbcTemplate.class);
        AnalyticsEventService events=new AnalyticsEventService(jdbc);
        assertThrows(IllegalArgumentException.class,()->events.record(1L,"s","made_up",null));
        assertThrows(IllegalArgumentException.class,()->events.record(1L,"s","checkout_completed",null));
        verifyNoInteractions(jdbc);
    }

    @Test void bestEffortObservationDoesNotFailBusinessResponse() {
        JdbcTemplate jdbc=mock(JdbcTemplate.class);
        when(jdbc.update(anyString(),any(),any(),any(),any(),any(),any(),any()))
                .thenThrow(new DataAccessResourceFailureException("test outage"));
        assertDoesNotThrow(()->new AnalyticsEventService(jdbc).recordBestEffort(1L,"s","view_menu"));
    }
}
