program tec_upstream
!! TEC from the unmodified IRI-2026 sources of irimodel.org, for scripts/check_tec_upstream.py.
!!
!! usage (the working directory must hold the model data files):
!!   tec_upstream mode year month day hour minute second glat glon alt_begin alt_end alt_step
!!     mode sub: IRI_SUB for the profile, then IRITEC from 0 km to the higher end of the altitude
!!               range in steps of 0.1 km, with all switches of the profile
!!     mode web: IRI_WEB, the interface of iritest.for, with the TEC limits 0 km and the higher end
!!               of the range. IRI_WEB integrates in steps of 1 km.
!! prints TEC (m^-2), the percentage of TEC above hmF2 and the electron density at the first height.
!! Switches as in the iri2026 driver: IRI-2026 defaults, jf(22) and jf(34) false.
!!
!! Part of iri2026 (IRI-2026 update by Xiangning Chu, LASP, University of Colorado Boulder).
implicit none
logical :: jf(50)
integer :: ymdhms(6), i, iyyyy, mmdd
real :: glat, glon, v(3), dhour, top, tecbo, tecto
real, save :: outf(20,1000), oarr(100), b(100,1000)
character(64) :: arg, mode

call get_command_argument(1, mode)
do i = 1,6
  call get_command_argument(i+1, arg); read(arg,*) ymdhms(i)
enddo
call get_command_argument(8, arg); read(arg,*) glat
call get_command_argument(9, arg); read(arg,*) glon
do i = 1,3
  call get_command_argument(9+i, arg); read(arg,*) v(i)
enddo

jf = .true.
jf([4,5,6,22,23,30,33,34,35,39,40,47]) = .false.

call read_ig_rz
call readapf107

iyyyy = ymdhms(1)
mmdd = ymdhms(2)*100 + ymdhms(3)
dhour = ymdhms(4) + ymdhms(5)/60. + ymdhms(6)/3600.
top = max(v(1), v(2))
outf = 0
oarr = 0
b = 0

if (mode == 'sub') then
  call IRI_SUB(jf, 0, glat, glon, iyyyy, mmdd, dhour+25., v(1), v(2), v(3), outf, oarr)
  call IRITEC(glat, glon, 0, jf, iyyyy, mmdd, dhour+25., 0., top, 0.1, oarr, tecbo, tecto)
  print '(3ES16.8)', tecbo+tecto, tecto/(tecbo+tecto)*100, outf(1,1)
else
  call iri_web(0, jf, glat, glon, iyyyy, mmdd, 1, dhour, 0., 0., top, 1, v(1), v(2), v(3), outf, b)
  print '(3ES16.8)', b(37,1), b(38,1), outf(1,1)
endif
end program tec_upstream
