// pricing-engine : Service B de la chaîne (GET /price).
//
// IMPORTANT : aucune bibliothèque d'observabilité ici (ni Prometheus, ni OpenTelemetry).
// Toute la télémétrie est extraite de l'extérieur par eBPF (Grafana Beyla).
//
// Le comportement est piloté par des variables d'environnement (on injecte les "pannes") :
//   BASE_LATENCY_MS  latence "normale" simulée (sleep)           défaut 15
//   JITTER_MS        gigue aléatoire ajoutée (0..JITTER_MS)      défaut 3
//   SLOW_RATE        proportion de requêtes lentes (0..1)        défaut 0
//   SLOW_LATENCY_MS  latence des requêtes lentes                 défaut 600
//   ERROR_RATE       proportion de réponses HTTP 500 (0..1)      défaut 0
//   CPU_WORK_MS      temps CPU réellement consommé / requête     défaut 1
package main

import (
	"encoding/json"
	"fmt"
	"log"
	"math/rand"
	"net/http"
	"os"
	"runtime"
	"strconv"
	"syscall"
	"time"
)

type config struct {
	baseMs, jitterMs, slowMs, cpuMs int
	slowRate, errRate               float64
}

func envInt(k string, d int) int {
	if v, err := strconv.Atoi(os.Getenv(k)); err == nil {
		return v
	}
	return d
}

func envFloat(k string, d float64) float64 {
	if v, err := strconv.ParseFloat(os.Getenv(k), 64); err == nil {
		return v
	}
	return d
}

// threadCPU renvoie le temps CPU consommé par le thread OS courant (RUSAGE_THREAD = 1 sous Linux).
// On mesure du temps CPU et non du temps "mur" : quand Kubernetes throttle le conteneur (limit CPU),
// le temps de pause n'est PAS compté. Le coût CPU par requête reste donc constant, et c'est
// la capacité (limit / coût) qui détermine le point de saturation.
func threadCPU() time.Duration {
	var ru syscall.Rusage
	if err := syscall.Getrusage(1, &ru); err != nil {
		return 0
	}
	return time.Duration(ru.Utime.Nano() + ru.Stime.Nano())
}

func burnCPU(d time.Duration) {
	if d <= 0 {
		return
	}
	runtime.LockOSThread()
	defer runtime.UnlockOSThread()
	start := threadCPU()
	x := 0
	for threadCPU()-start < d {
		x++
	}
	_ = x
}

var prices = map[string]float64{"book": 12.5, "laptop": 899.0, "phone": 499.0, "coffee": 3.2}

func main() {
	c := config{
		baseMs:   envInt("BASE_LATENCY_MS", 15),
		jitterMs: envInt("JITTER_MS", 3),
		slowMs:   envInt("SLOW_LATENCY_MS", 600),
		cpuMs:    envInt("CPU_WORK_MS", 1),
		slowRate: envFloat("SLOW_RATE", 0),
		errRate:  envFloat("ERROR_RATE", 0),
	}
	log.Printf("pricing-engine config: %+v GOMAXPROCS=%d", c, runtime.GOMAXPROCS(0))

	http.HandleFunc("/price", func(w http.ResponseWriter, r *http.Request) {
		w.Header().Set("Content-Type", "application/json")

		// 1) Injection d'erreur 500
		if rand.Float64() < c.errRate {
			w.WriteHeader(http.StatusInternalServerError)
			fmt.Fprint(w, `{"error":"injected pricing failure"}`)
			return
		}

		item := r.URL.Query().Get("item")
		qty, err := strconv.Atoi(r.URL.Query().Get("quantity"))
		if item == "" || err != nil || qty <= 0 {
			w.WriteHeader(http.StatusBadRequest)
			fmt.Fprint(w, `{"error":"item and quantity>0 required"}`)
			return
		}

		// 2) Travail CPU réel (c'est lui qui sature sous limit 100m)
		burnCPU(time.Duration(c.cpuMs) * time.Millisecond)

		// 3) Latence simulée : 95 % rapides / 5 % lentes (pause GC, verrou I/O...)
		lat := c.baseMs
		if rand.Float64() < c.slowRate {
			lat = c.slowMs
		}
		if c.jitterMs > 0 {
			lat += rand.Intn(c.jitterMs + 1)
		}
		time.Sleep(time.Duration(lat) * time.Millisecond)

		unit, ok := prices[item]
		if !ok {
			unit = 9.99
		}
		json.NewEncoder(w).Encode(map[string]any{
			"item": item, "quantity": qty, "unit_price": unit, "total": unit * float64(qty),
		})
	})

	log.Println("listening on :8080")
	log.Fatal(http.ListenAndServe(":8080", nil))
}
