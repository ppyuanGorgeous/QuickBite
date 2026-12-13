import com.laioffer.onlineorder.OnlineOrderApplication;
import org.springframework.boot.SpringApplication;
import org.springframework.context.ConfigurableApplicationContext;
import org.springframework.cache.CacheManager;
import javax.sql.DataSource;

/** Runs the real application and records benchmark-only configuration evidence, without a new API. */
class BenchmarkApplication {
    public static void main(String[] args) throws Exception {
        ConfigurableApplicationContext context = SpringApplication.run(OnlineOrderApplication.class, args);
        String cacheManager = context.getBean(CacheManager.class).getClass().getName();
        try (var connection = context.getBean(DataSource.class).getConnection()) {
            String url = connection.getMetaData().getURL();
            if (!url.matches("jdbc:postgresql://127\\.0\\.0\\.1:[0-9]+/onlineorder"))
                throw new IllegalStateException("Benchmark database must be an isolated loopback database");
            System.out.println("BENCHMARK_RUNTIME {\"cache_manager\":\"" + cacheManager +
                    "\",\"cache_type\":\"" + context.getEnvironment().getProperty("spring.cache.type") +
                    "\",\"database_url\":\"" + url + "\"}");
        }
    }
}
