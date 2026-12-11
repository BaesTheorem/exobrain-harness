// Place search for wifi-scout: ask Apple Maps (MapKit) for a venue by name, near the venue's position.
//
// stdin:  one JSON object for each line: {"id": "...", "q": "name", "lat": 39.1, "lon": -94.5, "span": 3000, "inside": false}
//         "inside": true asks for places in the region only. Without it the region is a preference.
// stdout: one JSON object for each line: {"id": "...", "error": 0, "items": [{name, number, street, city, lat, lon, cat}]}
//
// error 0 is an answer (a search that finds no place gives an empty list). Any other value is "no answer":
// the MapKit error code, where 3 says that Apple limits the rate of requests. wscout_places.py compiles this
// file one time and keeps the program in the cache folder. It needs no account and no key.

import Foundation
import MapKit

struct Query { let id: String; let q: String; let lat: Double; let lon: Double; let span: Double; let inside: Bool }

var queries: [Query] = []
while let line = readLine() {
    guard let data = line.data(using: .utf8),
          let obj = (try? JSONSerialization.jsonObject(with: data)) as? [String: Any],
          let id = obj["id"] as? String, let q = obj["q"] as? String,
          let lat = obj["lat"] as? Double, let lon = obj["lon"] as? Double else { continue }
    queries.append(Query(id: id, q: q, lat: lat, lon: lon, span: (obj["span"] as? Double) ?? 3000,
                         inside: (obj["inside"] as? Bool) ?? false))
}

let pause = 1.3            // seconds between requests: Apple permits approximately 50 in a minute
let throttleWait = 25.0    // seconds to wait after Apple refuses a request for its rate
let notFound = 4           // MKError.placemarkNotFound: the search has no place with this name

func emit(_ q: Query, _ error: Int, _ items: [[String: Any]]) {
    let out: [String: Any] = ["id": q.id, "error": error, "items": items]
    if let data = try? JSONSerialization.data(withJSONObject: out), let text = String(data: data, encoding: .utf8) {
        print(text)
        fflush(stdout)
    }
}

func run(_ i: Int, _ attempt: Int) {
    if i >= queries.count { exit(0) }
    let q = queries[i]
    let request = MKLocalSearch.Request()
    request.naturalLanguageQuery = q.q
    request.region = MKCoordinateRegion(center: CLLocationCoordinate2D(latitude: q.lat, longitude: q.lon),
                                        latitudinalMeters: q.span, longitudinalMeters: q.span)
    request.resultTypes = .pointOfInterest
    if q.inside, #available(macOS 15.0, *) { request.regionPriority = .required }
    MKLocalSearch(request: request).start { response, error in
        let code = (error as NSError?)?.code ?? 0
        if code == 3 && attempt < 3 {
            DispatchQueue.main.asyncAfter(deadline: .now() + throttleWait) { run(i, attempt + 1) }
            return
        }
        var items: [[String: Any]] = []
        for m in response?.mapItems ?? [] {
            let p = m.placemark
            items.append(["name": m.name ?? "", "number": p.subThoroughfare ?? "", "street": p.thoroughfare ?? "",
                          "city": p.locality ?? "", "lat": p.coordinate.latitude, "lon": p.coordinate.longitude,
                          "cat": (m.pointOfInterestCategory?.rawValue ?? "").replacingOccurrences(of: "MKPOICategory", with: "")])
        }
        emit(q, code == notFound ? 0 : code, items)
        DispatchQueue.main.asyncAfter(deadline: .now() + pause) { run(i + 1, 0) }
    }
}

// A request that gets no reply must not hold the caller: stop after a limit that grows with the work.
DispatchQueue.main.asyncAfter(deadline: .now() + 90.0 + 12.0 * Double(queries.count)) { exit(2) }
run(0, 0)
RunLoop.main.run()
