# Grounds check

Stations considered: 59

ground_id                                name       lat       lon                             nearest_station  nearest_km
      g01            IIT Delhi cricket ground 28.544118 77.188954            Sri Aurobindo Marg, Delhi - DPCC        1.43
      g02        Hindu College cricket ground 28.683187 77.210766                   Ashok Vihar, Delhi - DPCC        3.15
      g03                          JNU ground 28.540300 77.166400            Sri Aurobindo Marg, Delhi - DPCC        2.53
      g04                Jamia cricket ground 28.562200 77.280500          CRRI Mathura Road, New Delhi - IMD        1.40
      g05                  DTU cricket ground 28.752722 77.116155                       DTU, New Delhi - CPCB        0.56
      g06                 NSUT cricket ground 28.609300 77.036900                   NSIT Dwarka, Delhi - CPCB        0.43
      g07          Amity Noida cricket ground 28.544600 77.334900             Sector - 125, Noida, UP - UPPCB        1.15
      g08                  SNU cricket ground 28.526700 77.574500 Knowledge Park - III, Greater Noida - UPPCB       10.85
      g09                      Bennett ground 28.451300 77.584200 Knowledge Park - III, Greater Noida - UPPCB       10.27
      g10         Manav Rachna cricket ground 28.450122 77.285508                Sector 30, Faridabad - HSPCB        3.66
      g11    Ashoka University cricket ground 28.947000 77.101200                        Narela, Delhi - DPCC       13.81
      g12    IIIT Delhi cricket practice nets 28.548410 77.273910          CRRI Mathura Road, New Delhi - IMD        0.31
      g13 DDA Dwarka Sector 17 cricket ground 28.590678 77.025731                   NSIT Dwarka, Delhi - CPCB        2.15

Selection rule on the active set: {'has_near': True, 'has_far': True, 'n_near': 5, 'n_far': 2}
Suggested active set: ['g12', 'g06', 'g05', 'g08', 'g11', 'g07', 'g04', 'g01', 'g13', 'g02', 'g10']

Only grounds marked facility_verified are eligible for the suggested active set. geocode_km is the gap between the seed point and the campus found by Nominatim; cricket_ways_800m counts OSM cricket pitches within 800 m. Source citations and coordinate limits are in data/ground_verification.md; pins without field-level GPS evidence still need visual confirmation before being treated as exact pitch locations.