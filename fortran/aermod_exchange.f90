      module aermod_exchange

!!    ~ ~ ~ PURPOSE ~ ~ ~
!!    External stepping and exchange mode for coupling AERMOD through the
!!    Basic Model Interface (BMI). The mode is off unless AERMOD is started
!!    with --exchange as its last argument; with it off, none of this code
!!    changes what AERMOD does.
!!
!!    In exchange mode AERMOD pauses once an hour, at the top of the hour
!!    loop, before the hour's meteorology is read, and waits for commands on
!!    standard input. Values read while paused are those of the hour just
!!    completed. Values set while paused are put in place for the next hour
!!    after AERMOD has read that hour's own emissions (exch_apply), so the
!!    hourly emissions file doesn't overwrite them, and apply to that hour
!!    only; after it AERMOD goes back to its own inputs.
!!
!!    The hour's values at every receptor, for every source group and output
!!    type, are summed where AERMOD sums them (SUMVAL, SUMBACK, SUMBACK_NO2,
!!    SUMVALPSD), in the same order, so they are AERMOD's own 1-hour values
!!    to the bit, in AERMOD's output units, background included where the
!!    group has it.
!!
!!    Replies go to standard output, one per line, each starting with "@".
!!    Arrays cross as raw 8-byte reals after a line that gives their length
!!    (@bin n out, @send in), through the C helpers in exchange_io.c.
!!    AERMOD's own console messages go to exchange.log in the run folder.
!!    The protocol follows swatplus-bmi's (docs/exchange.md).

      use, intrinsic :: iso_c_binding, only : c_int, c_char, c_size_t, c_double, c_null_char
      use, intrinsic :: ieee_arithmetic, only : ieee_is_finite, ieee_is_nan, ieee_value, ieee_quiet_nan

      implicit none

      private
      public :: xch_sum, xch_hr, exch_argc, exch_pause, exch_apply, exch_end, exch_o3, exch_nox

      logical :: xch_sum = .false.        !! sum the hour's values (set once the run has started)
      real(8), dimension(:,:,:), allocatable :: xch_hr   !! the hour's values (receptor, group, type)

      integer, parameter :: protocol = 2  !! protocol version
      logical :: xch_on = .false.         !! exchange mode is on
      integer(c_int) :: bin_in = -1       !! the command channel's descriptor, for arrays in
      integer(c_int) :: bin_out = -1      !! the reply channel's, for replies and arrays out
      logical :: started = .false.        !! the start line has been sent
      integer :: hours_done = 0           !! hours of meteorology passed through (exch_apply)
      integer :: run_left = 0             !! hours to run before the next pause
      logical :: run_free = .false.       !! run to the end without pausing

      !! the hour last put in place
      integer :: hr_date = 0              !! YYYYMMDDHH
      logical :: hr_calm = .false.
      logical :: hr_miss = .false.

      !! values set for the next hour, by source
      real(8), dimension(:), allocatable :: q_set, ts_set, vs_set
      logical, dimension(:), allocatable :: q_on, ts_on, vs_on
      !! AERMOD's own values while set ones stand in, put back at the next pause
      real(8), dimension(:), allocatable :: q_own, ts_own, vs_own
      logical :: put_back = .false.
      character(len=*), parameter :: settable_list = "emission_rate, exit_temperature, exit_velocity, ozone, nox"
      !! the values used in the hour just done
      real(8), dimension(:), allocatable :: q_used, ts_used, vs_used

      !! background ozone and NOx by sector (AERMOD has up to 6), in the hourly
      !! file's own units: a value set stands in for the file's value for the
      !! next hour, before AERMOD's own checks (O3EXT, NOXEXT)
      real(8), dimension(6) :: o3_set = 0.d0, o3_used = 0.d0, nox_set = 0.d0, nox_used = 0.d0
      logical, dimension(6) :: o3_on = .false., nox_on = .false.

      interface
        function axc_dup (fd) bind(c, name="axc_dup")
          import :: c_int
          integer(c_int), value :: fd
          integer(c_int) :: axc_dup
        end function axc_dup
        function axc_read (fd, buf, n) bind(c, name="axc_read")
          import :: c_int, c_size_t, c_double
          integer(c_int), value :: fd
          real(c_double), dimension(*) :: buf
          integer(c_size_t), value :: n
          integer(c_int) :: axc_read
        end function axc_read
        function axc_write (fd, buf, n) bind(c, name="axc_write")
          import :: c_int, c_size_t, c_double
          integer(c_int), value :: fd
          real(c_double), dimension(*) :: buf
          integer(c_size_t), value :: n
          integer(c_int) :: axc_write
        end function axc_write
        function axc_write_line (fd, line, n) bind(c, name="axc_write_line")
          import :: c_int, c_char, c_size_t
          integer(c_int), value :: fd
          character(kind=c_char), dimension(*) :: line
          integer(c_size_t), value :: n
          integer(c_int) :: axc_write_line
        end function axc_write_line
        function axc_fork () bind(c, name="axc_fork")
          import :: c_int
          integer(c_int) :: axc_fork
        end function axc_fork
        function axc_map_path (old_root, new_root, path, out, outlen) bind(c, name="axc_map_path")
          import :: c_int, c_char
          character(kind=c_char), dimension(*), intent(in) :: old_root, new_root, path
          character(kind=c_char), dimension(*) :: out
          integer(c_int), value :: outlen
          integer(c_int) :: axc_map_path
        end function axc_map_path
        function axc_chdir_mapped (old_root, new_root) bind(c, name="axc_chdir_mapped")
          import :: c_int, c_char
          character(kind=c_char), dimension(*), intent(in) :: old_root, new_root
          integer(c_int) :: axc_chdir_mapped
        end function axc_chdir_mapped
        function axc_remap_read (fd, path) bind(c, name="axc_remap_read")
          import :: c_int, c_char
          integer(c_int), value :: fd
          character(kind=c_char), dimension(*), intent(in) :: path
          integer(c_int) :: axc_remap_read
        end function axc_remap_read
        function axc_detach (err_path) bind(c, name="axc_detach")
          import :: c_int, c_char
          character(kind=c_char), dimension(*), intent(in) :: err_path
          integer(c_int) :: axc_detach
        end function axc_detach
        function axc_open (path, for_write) bind(c, name="axc_open")
          import :: c_int, c_char
          character(kind=c_char), dimension(*), intent(in) :: path
          integer(c_int), value :: for_write
          integer(c_int) :: axc_open
        end function axc_open
        function axc_dup2 (from, to) bind(c, name="axc_dup2")
          import :: c_int
          integer(c_int), value :: from, to
          integer(c_int) :: axc_dup2
        end function axc_dup2
        subroutine axc_close (fd) bind(c, name="axc_close")
          import :: c_int
          integer(c_int), value :: fd
        end subroutine axc_close
      end interface

      integer, parameter :: unit_max = 100000   !! highest unit number a branch looks at (AERMOD's start at 100)

      contains

!!    --------------------------------------------------------------------
      integer function exch_argc ()

!!    called in place of command_argument_count() in AERMOD's main program:
!!    turns exchange mode on when --exchange is the last argument, returns
!!    the count without it, opens the reply channels and moves console
!!    messages to exchange.log

      character(len=64) :: arg
      integer :: i, n

      n = command_argument_count()
      exch_argc = n
      do i = 1, n
        call get_command_argument (i, arg)
        if (trim(arg) == "--exchange") then
          if (i /= n) then
            write (0, '(a)') "aermod: --exchange must be the last argument"
            error stop 2
          end if
          xch_on = .true.
          exch_argc = n - 1
        end if
      end do
      if (.not. xch_on) return

      bin_in = axc_dup (0_c_int)
      bin_out = axc_dup (1_c_int)
      if (bin_in < 0 .or. bin_out < 0) then
        write (0, '(a)') "exchange mode: can't duplicate standard input and output"
        error stop 5
      end if

      !! replies have standard output to themselves; unit 6 (the console) goes to a file
      open (6, file="exchange.log", action="write", status="replace")

      end function exch_argc

!!    --------------------------------------------------------------------
      subroutine start

!!    the first pause: checks the run can be stepped, sizes the arrays and
!!    sends the start line

      use main1, only : numsrc, numrec, numgrp, numtyp, l_maxdcont, runttrm2

      if (l_maxdcont) call refuse ("MAXDCONT (it saves each hour's emissions before they can be set)")
      if (runttrm2) call refuse ("TTRM2 (the TTRM comparison option)")

      allocate (xch_hr(numrec, numgrp, numtyp))
      xch_hr = 0.d0
      allocate (q_set(numsrc), ts_set(numsrc), vs_set(numsrc))
      allocate (q_on(numsrc), ts_on(numsrc), vs_on(numsrc))
      allocate (q_own(numsrc), ts_own(numsrc), vs_own(numsrc))
      allocate (q_used(numsrc), ts_used(numsrc), vs_used(numsrc))
      q_set = 0.d0; ts_set = 0.d0; vs_set = 0.d0
      q_on = .false.; ts_on = .false.; vs_on = .false.
      q_own = 0.d0; ts_own = 0.d0; vs_own = 0.d0
      q_used = 0.d0; ts_used = 0.d0; vs_used = 0.d0
      o3_used = ieee_value(1.d0, ieee_quiet_nan)
      nox_used = ieee_value(1.d0, ieee_quiet_nan)

      xch_sum = .true.
      started = .true.
      call reply ("@start " // itoa(protocol) // " " // itoa(numsrc) // " " // itoa(numrec) // " " // &
                  itoa(numgrp) // " " // itoa(numtyp))

      end subroutine start

!!    --------------------------------------------------------------------
      subroutine refuse (what)

      character(len=*), intent(in) :: what

      call reply ("@error exchange mode does not support " // what)
      write (0, '(a)') "exchange mode does not support " // what
      error stop 4

      end subroutine refuse

!!    --------------------------------------------------------------------
      subroutine exch_pause

!!    called in HRLOOP at the top of each pass of the hour loop, before
!!    METEXT: puts AERMOD's own values back, reports the hours done and
!!    waits for commands

      if (.not. xch_on) return
      if (.not. started) call start

      call restore_own
      if (run_free .or. run_left > 0) return
      call reply ("@paused " // itoa(hours_done) // " " // itoa(hr_date))
      call serve (.false.)

      end subroutine exch_pause

!!    --------------------------------------------------------------------
      subroutine exch_apply

!!    called in HRLOOP once the hour's meteorology, emissions, background,
!!    ozone and NOx are read, and before the hour is computed: puts values
!!    set while paused in place for this hour, then forgets them

      use main1, only : numsrc, aqs, ats, avs, fulldate, clmhr, msghr

      integer :: i

      if (.not. xch_on) return

      hours_done = hours_done + 1
      if (run_left > 0) run_left = run_left - 1
      hr_date = fulldate
      hr_calm = clmhr
      hr_miss = msghr
      xch_hr = 0.d0

      put_back = any(q_on) .or. any(ts_on) .or. any(vs_on)
      do i = 1, numsrc
        q_own(i) = aqs(i)
        ts_own(i) = ats(i)
        vs_own(i) = avs(i)
        if (q_on(i)) aqs(i) = q_set(i)
        !! as AERMOD treats an hourly emissions file's values (HRQEXT)
        if (ts_on(i)) then
          ats(i) = ts_set(i)
          if (ats(i) == 0.d0) ats(i) = -1.0d-5
        end if
        if (vs_on(i)) then
          avs(i) = vs_set(i)
          if (avs(i) < 1.0d-5) avs(i) = 1.0d-5
        end if
        q_used(i) = aqs(i)
        ts_used(i) = ats(i)
        vs_used(i) = avs(i)
      end do
      q_on = .false.
      ts_on = .false.
      vs_on = .false.
      !! O3EXT and NOXEXT ran before this, in the same hour
      o3_on = .false.
      nox_on = .false.

      end subroutine exch_apply

!!    --------------------------------------------------------------------
      subroutine exch_o3 (i, conc)

!!    called in O3EXT right after the hourly ozone file's record for sector i
!!    is read, before AERMOD checks it, converts it and applies its minimum
!!    on stable hours: a value set while paused stands in for the file's

      integer, intent(in) :: i
      real(8), intent(inout) :: conc

      if (.not. xch_on) return
      if (o3_on(i)) conc = o3_set(i)
      o3_used(i) = conc

      end subroutine exch_o3

!!    --------------------------------------------------------------------
      subroutine exch_nox (i, conc)

!!    as exch_o3, for the hourly NOx file (NOXEXT, GRSM)

      integer, intent(in) :: i
      real(8), intent(inout) :: conc

      if (.not. xch_on) return
      if (nox_on(i)) conc = nox_set(i)
      nox_used(i) = conc

      end subroutine exch_nox

!!    --------------------------------------------------------------------
      integer function sectors (name)

!!    ozone or NOx sectors whose hourly values AERMOD reads this run; 0 when
!!    it reads none (no NO2 option that uses them, or no hourly file)

      use main1, only : pvmrm, olm, runttrm, grsm, l_o3hourly, l_noxhourly, numo3sects, numnoxsects

      character(len=*), intent(in) :: name

      sectors = 0
      if (name == "ozone") then
        if ((pvmrm .or. olm .or. runttrm .or. grsm) .and. l_o3hourly) sectors = numo3sects
      else if (name == "nox") then
        if (grsm .and. l_noxhourly) sectors = numnoxsects
      end if

      end function sectors

!!    --------------------------------------------------------------------
      logical function has_file (name, i)

      use main1, only : l_o3file, l_noxfile

      character(len=*), intent(in) :: name
      integer, intent(in) :: i

      if (name == "ozone") then
        has_file = l_o3file(i)
      else
        has_file = l_noxfile(i)
      end if

      end function has_file

!!    --------------------------------------------------------------------
      subroutine check_sector (name, i, v, msg)

!!    leaves msg empty if sector i of ozone or nox takes v

      character(len=*), intent(in) :: name
      integer, intent(in) :: i
      real(8), intent(in) :: v
      character(len=*), intent(inout) :: msg
      integer :: n

      n = sectors(name)
      if (n == 0) then
        if (name == "ozone") then
          msg = "ozone can be set only in a run that reads an hourly ozone file (OZONEFIL) for OLM, PVMRM, TTRM or GRSM"
        else
          msg = "nox can be set only in a GRSM run that reads an hourly NOx file (NOX_FILE)"
        end if
      else if (i < 1 .or. i > n) then
        msg = name // " sector " // itoa(i) // " is outside 1.." // itoa(n)
      else if (.not. has_file(name, i)) then
        msg = name // " sector " // itoa(i) // " has no hourly file; only sectors read from one can be set"
      else if (.not. ieee_is_finite(v)) then
        msg = name // " for sector " // itoa(i) // " is not finite"
      else if (v < 0.d0) then
        msg = name // " must be 0 or more (AERMOD reads a negative value as missing)"
      else if (name == "ozone" .and. v >= 900.d0) then
        msg = "ozone must be under 900 in the file's units (AERMOD reads 900 and over as missing)"
      end if

      end subroutine check_sector

!!    --------------------------------------------------------------------
      subroutine restore_own

      use main1, only : aqs, ats, avs

      if (.not. put_back) return
      aqs(1:size(q_own)) = q_own
      ats(1:size(ts_own)) = ts_own
      avs(1:size(vs_own)) = vs_own
      put_back = .false.

      end subroutine restore_own

!!    --------------------------------------------------------------------
      subroutine exch_end

!!    called in HRLOOP after the hour loop: reports the end and waits until
!!    told to finish, then AERMOD writes its tables and files

      use main1, only : runerr

      if (.not. xch_on) return
      if (.not. started) call start

      call restore_own
      if (runerr) then
        call reply ("@ended " // itoa(hours_done) // " " // itoa(hr_date) // " error")
      else
        call reply ("@ended " // itoa(hours_done) // " " // itoa(hr_date))
      end if
      if (.not. run_free) call serve (.true.)

      end subroutine exch_end

!!    --------------------------------------------------------------------
      subroutine serve (at_end)

!!    reads and answers commands until one lets the run go on

      logical, intent(in) :: at_end
      character(len=4096) :: line
      character(len=64) :: word, name
      integer :: ios, n, i
      real(8) :: v

      do
        read (5, '(a)', iostat=ios) line
        if (ios /= 0) then
          !! the caller is gone: stop where we are
          error stop 3
        end if
        word = ""
        read (line, *, iostat=ios) word

        select case (trim(word))

        case ("run")
          n = 1
          read (line, *, iostat=ios) word, n
          if (ios /= 0) n = 1
          if (at_end) then
            call reply ("@error the run has ended; send finish")
          else if (n < 1) then
            call reply ("@error run needs an hour count of 1 or more")
          else
            run_left = n
            return
          end if

        case ("finish")
          !! run to the end without pausing and let AERMOD complete
          run_free = .true.
          return

        case ("info")
          call send_info

        case ("names")
          read (line, *, iostat=ios) word, name
          if (ios /= 0) then
            call reply ("@error names needs sources, source_types, groups or types")
          else
            call send_names (trim(name))
          end if

        case ("get")
          read (line, *, iostat=ios) word, name
          if (ios /= 0) then
            call reply ("@error get needs a variable name")
          else
            call send_values (trim(name))
          end if

        case ("set")
          read (line, *, iostat=ios) word, name, i, v
          if (ios /= 0) then
            call reply ("@error set needs a variable name, a 1-based source or sector index and a value")
          else if (at_end) then
            call reply ("@error the run has ended; nothing left to set")
          else
            call set_one (trim(name), i, v)
          end if

        !! a command with an array to follow is refused before @send, so the caller
        !! sends no bytes; after @send it sends exactly the count given
        case ("setv")
          read (line, *, iostat=ios) word, name, n
          if (ios /= 0 .or. n < 0) then
            call reply ("@error setv needs a variable name and a value count")
          else if (at_end) then
            call reply ("@error the run has ended; nothing left to set")
          else
            call set_all (trim(name), n)
          end if

        case ("ping")
          call reply ("@ok")

        case ("flush")
          !! everything AERMOD has written, on disk, so a copy of the run folder is whole
          call flush_units
          call reply ("@ok")

        case ("branch")
          if (at_end) then
            call reply ("@error the run has ended; nothing left to branch")
          else
            call branch (line)
          end if

        case ("echo")
          !! the array sent, sent back: a check of the channel itself
          read (line, *, iostat=ios) word, n
          if (ios /= 0 .or. n < 0) then
            call reply ("@error echo needs a value count")
          else
            call echo (n)
          end if

        case ("stop")
          !! stop now, without completing the run
          call reply ("@bye")
          stop

        case default
          call reply ("@error unknown command: " // trim(word))

        end select
      end do

      end subroutine serve

!!    --------------------------------------------------------------------
      subroutine send_info

      use main1, only : numsrc, numrec, numgrp, numtyp, isdate, iedate

      call reply ("@info " // itoa(protocol) // " " // itoa(numsrc) // " " // itoa(numrec) // " " // &
                  itoa(numgrp) // " " // itoa(numtyp) // " " // itoa(isdate) // " " // itoa(iedate))

      end subroutine send_info

!!    --------------------------------------------------------------------
      subroutine send_names (kind)

!!    AERMOD's identifiers, which never hold spaces, on one line

      use main1, only : numsrc, numgrp, numtyp, srcid, srctyp, grpid, outtyp, o3filunits, noxfilunits

      character(len=*), intent(in) :: kind
      character(len=:), allocatable :: out
      integer :: i, n

      select case (kind)
      case ("sources")
        out = "@names " // itoa(numsrc)
        do i = 1, numsrc
          out = out // " " // trim(srcid(i))
        end do
      case ("source_types")
        out = "@names " // itoa(numsrc)
        do i = 1, numsrc
          out = out // " " // trim(srctyp(i))
        end do
      case ("groups")
        out = "@names " // itoa(numgrp)
        do i = 1, numgrp
          out = out // " " // trim(grpid(i))
        end do
      case ("types")
        out = "@names " // itoa(numtyp)
        do i = 1, numtyp
          out = out // " " // trim(outtyp(i))
        end do
      case ("ozone_sectors", "nox_sectors")
        !! one entry per sector: the hourly file's units, or - for none
        n = sectors(kind(1:index(kind, "_") - 1))
        out = "@names " // itoa(n)
        do i = 1, n
          if (.not. has_file(kind(1:index(kind, "_") - 1), i)) then
            out = out // " -"
          else if (kind == "ozone_sectors") then
            out = out // " " // trim(o3filunits)
          else
            out = out // " " // trim(noxfilunits)
          end if
        end do
      case default
        call reply ("@error unknown names: " // kind // &
                    " (sources, source_types, groups, types, ozone_sectors or nox_sectors)")
        return
      end select
      call reply (out)

      end subroutine send_names

!!    --------------------------------------------------------------------
      subroutine send_values (name)

      use main1, only : numsrc, numrec, srctyp, axr, ayr, azelev, azhill, azflag, axs, ays

      character(len=*), intent(in) :: name
      real(8), dimension(:), allocatable :: val
      integer :: i

      select case (name)
      case ("hourly_value")
        !! receptor fastest, then group, then output type
        val = reshape(xch_hr, [size(xch_hr)])
      case ("hour")
        val = [dble(hr_date), merge(1.d0, 0.d0, hr_calm), merge(1.d0, 0.d0, hr_miss)]
      case ("receptor_x")
        val = axr(1:numrec)
      case ("receptor_y")
        val = ayr(1:numrec)
      case ("receptor_elevation")
        val = azelev(1:numrec)
      case ("receptor_hill_height")
        val = azhill(1:numrec)
      case ("receptor_flagpole")
        val = azflag(1:numrec)
      case ("source_x")
        val = axs(1:numsrc)
      case ("source_y")
        val = ays(1:numsrc)
      case ("emission_rate")
        val = q_used
      case ("ozone")
        val = o3_used(1:sectors("ozone"))
      case ("nox")
        val = nox_used(1:sectors("nox"))
      case ("exit_temperature", "exit_velocity")
        if (name == "exit_temperature") then
          val = ts_used
        else
          val = vs_used
        end if
        do i = 1, numsrc
          if (srctyp(i)(1:5) /= "POINT") val(i) = ieee_value(1.d0, ieee_quiet_nan)
        end do
      case default
        call reply ("@error unknown variable: " // name)
        return
      end select
      call send_array (val)

      end subroutine send_values

!!    --------------------------------------------------------------------
      subroutine set_one (name, i, v)

      use main1, only : numsrc

      character(len=*), intent(in) :: name
      integer, intent(in) :: i
      real(8), intent(in) :: v
      character(len=256) :: msg

      if (name == "ozone" .or. name == "nox") then
        msg = ""
        call check_sector (name, i, v, msg)
        if (msg /= "") then
          call reply ("@error " // trim(msg))
        else
          call put (name, i, v)
          call reply ("@ok")
        end if
        return
      end if
      if (i < 1 .or. i > numsrc) then
        call reply ("@error source index " // itoa(i) // " is outside 1.." // itoa(numsrc))
        return
      end if
      if (.not. ieee_is_finite(v)) then
        call reply ("@error " // name // " must be a finite number")
        return
      end if
      msg = ""
      call check_source (name, i, msg)
      if (msg /= "") then
        call reply ("@error " // trim(msg))
        return
      end if
      call put (name, i, v)
      call reply ("@ok")

      end subroutine set_one

!!    --------------------------------------------------------------------
      subroutine set_all (name, n)

!!    one value per source; NaN leaves a source to AERMOD. All or nothing:
!!    one value refused refuses them all

      use main1, only : numsrc

      character(len=*), intent(in) :: name
      integer, intent(in) :: n
      real(8), dimension(:), allocatable :: val
      character(len=256) :: msg
      integer :: i

      if (.not. settable(name)) then
        call reply ("@error " // name // " can't be set (" // settable_list // ")")
        return
      end if
      if (name == "ozone" .or. name == "nox") then
        call set_sectors (name, n)
        return
      end if
      if (n /= numsrc) then
        call reply ("@error setv " // name // " needs one value per source, " // itoa(numsrc))
        return
      end if
      allocate (val(n))
      call reply ("@send")
      call get_bytes (val, 8_c_size_t * size(val, kind=c_size_t))

      msg = ""
      do i = 1, n
        if (ieee_is_nan(val(i))) cycle
        if (.not. ieee_is_finite(val(i))) then
          msg = name // " for source " // itoa(i) // " is not finite"
        else
          call check_source (name, i, msg)
        end if
        if (msg /= "") exit
      end do
      if (msg /= "") then
        call reply ("@error " // trim(msg))
        return
      end if
      do i = 1, n
        if (.not. ieee_is_nan(val(i))) call put (name, i, val(i))
      end do
      call reply ("@ok")

      end subroutine set_all

!!    --------------------------------------------------------------------
      logical function settable (name)

      character(len=*), intent(in) :: name

      settable = name == "emission_rate" .or. name == "exit_temperature" .or. name == "exit_velocity" .or. &
                 name == "ozone" .or. name == "nox"

      end function settable

!!    --------------------------------------------------------------------
      subroutine check_source (name, i, msg)

!!    leaves msg empty if source i takes name as given

      use main1, only : srctyp, srcid

      character(len=*), intent(in) :: name
      integer, intent(in) :: i
      character(len=*), intent(inout) :: msg

      if (.not. settable(name)) then
        msg = name // " can't be set (" // settable_list // ")"
      else if (name /= "emission_rate" .and. trim(srctyp(i)) /= "POINT") then
        !! capped and horizontal stacks have their parameters adjusted at setup
        msg = name // " can be set only for POINT sources; " // trim(srcid(i)) // " is " // trim(srctyp(i))
      end if

      end subroutine check_source

!!    --------------------------------------------------------------------
      subroutine put (name, i, v)

      character(len=*), intent(in) :: name
      integer, intent(in) :: i
      real(8), intent(in) :: v

      select case (name)
      case ("emission_rate")
        q_set(i) = v
        q_on(i) = .true.
      case ("exit_temperature")
        ts_set(i) = v
        ts_on(i) = .true.
      case ("exit_velocity")
        vs_set(i) = v
        vs_on(i) = .true.
      case ("ozone")
        o3_set(i) = v
        o3_on(i) = .true.
      case ("nox")
        nox_set(i) = v
        nox_on(i) = .true.
      end select

      end subroutine put

!!    --------------------------------------------------------------------
      subroutine set_sectors (name, n)

!!    one value per ozone or NOx sector; NaN leaves a sector to its file.
!!    All or nothing, as set_all

      character(len=*), intent(in) :: name
      integer, intent(in) :: n
      real(8), dimension(:), allocatable :: val
      character(len=256) :: msg
      integer :: i

      msg = ""
      if (sectors(name) == 0) then
        call check_sector (name, 1, 0.d0, msg)
      else if (n /= sectors(name)) then
        msg = "setv " // name // " needs one value per sector, " // itoa(sectors(name))
      end if
      if (msg /= "") then
        call reply ("@error " // trim(msg))
        return
      end if
      allocate (val(n))
      call reply ("@send")
      call get_bytes (val, 8_c_size_t * size(val, kind=c_size_t))

      msg = ""
      do i = 1, n
        if (ieee_is_nan(val(i))) cycle
        call check_sector (name, i, val(i), msg)
        if (msg /= "") exit
      end do
      if (msg /= "") then
        call reply ("@error " // trim(msg))
        return
      end if
      do i = 1, n
        if (.not. ieee_is_nan(val(i))) call put (name, i, val(i))
      end do
      call reply ("@ok")

      end subroutine set_sectors

!!    --------------------------------------------------------------------
      subroutine flush_units

      integer :: u
      logical :: op

      do u = 1, unit_max
        if (u == 5) cycle
        inquire (unit=u, opened=op)
        if (op) flush (u)
      end do

      end subroutine flush_units

!!    --------------------------------------------------------------------
      subroutine branch (line)

!!    branch "<old root>" "<new root>" "<command fifo>" "<reply fifo>"
!!
!!    duplicates this paused AERMOD with fork. The caller first sends flush
!!    and copies the run folder <old root> to <new root>. The parent replies
!!    @branched <pid> and goes on as before. The child moves to its working
!!    folder's place in <new root>; gives each file it reads (ACTION='READ':
!!    meteorology, hourly emissions, background, ozone, NOx) a descriptor of
!!    its own at the same offset, so the two processes' reads no longer move
!!    each other; closes each file it writes and opens it again, at its end,
!!    in <new root>; then talks over the two named pipes and replies there
!!    with the same @paused line. Refused when AERMOD writes a file outside
!!    <old root>, which the copy doesn't have. Not on Windows, which has no
!!    fork.

      character(len=*), intent(in) :: line
      character(len=16) :: word
      character(len=1024) :: old_root, new_root, fifo_in, fifo_out
      character(len=2048) :: msg
      character(len=4096) :: mapped
      character(len=1024) :: nm
      character(len=16) :: act, acc, frm
      integer :: ios, u, k, rl, fd
      integer(c_int) :: pid, rc
      logical :: op, nd
      !! written units, to open again after the move
      integer, dimension(:), allocatable :: w_unit, w_recl
      character(len=4096), dimension(:), allocatable :: w_name
      character(len=16), dimension(:), allocatable :: w_acc, w_frm, w_act
      integer :: nw

      read (line, *, iostat=ios) word, old_root, new_root, fifo_in, fifo_out
      if (ios /= 0) then
        call reply ('@error branch needs "<old root>" "<new root>" "<command fifo>" "<reply fifo>"')
        return
      end if
      call check_units (trim(old_root), trim(new_root), msg)
      if (msg /= "") then
        call reply ("@error can't branch: " // trim(msg))
        return
      end if

      call flush_units
      pid = axc_fork ()
      if (pid < 0) then
        call reply ("@error branching needs fork, which this platform doesn't have")
        return
      end if
      if (pid > 0) then
        call reply ("@branched " // itoa(int(pid)))
        return
      end if

      !! the child. Its copies of the parent's channels go first, or the parent's
      !! caller would never see the end of the parent's replies
      call axc_close (bin_in)
      call axc_close (bin_out)

      !! files read: a descriptor of their own, at the same place. Files written:
      !! remembered as the copy's path, and closed. Both before the move, while
      !! relative names still lead to the parent's files
      allocate (w_unit(0), w_recl(0), w_name(0), w_acc(0), w_frm(0), w_act(0))
      nw = 0
      do u = 1, unit_max
        if (u == 5) cycle
        inquire (unit=u, opened=op)
        if (.not. op) cycle
        inquire (unit=u, named=nd, name=nm, action=act, access=acc, form=frm, recl=rl)
        if (.not. nd) cycle
        rc = axc_map_path (trim(old_root) // c_null_char, trim(new_root) // c_null_char, &
                           trim(nm) // c_null_char, mapped, len(mapped, kind=c_int))
        if (rc < 0) error stop 4
        k = index(mapped, c_null_char)
        mapped = mapped(1:k-1)
        if (trim(act) == "READ") then
          fd = fnum(u)
          if (axc_remap_read (int(fd, c_int), trim(mapped) // c_null_char) /= 0) error stop 4
        else
          close (u)
          nw = nw + 1
          w_unit = [w_unit, u]
          w_recl = [w_recl, rl]
          w_name = [character(len=4096) :: w_name, mapped]
          w_acc = [character(len=16) :: w_acc, acc]
          w_frm = [character(len=16) :: w_frm, frm]
          w_act = [character(len=16) :: w_act, act]
        end if
      end do

      if (axc_chdir_mapped (trim(old_root) // c_null_char, trim(new_root) // c_null_char) /= 0) error stop 4
      rc = axc_detach ("exchange.err" // c_null_char)
      do k = 1, nw
        if (trim(w_acc(k)) == "STREAM") then
          open (w_unit(k), file=trim(w_name(k)), access="stream", form=trim(w_frm(k)), &
                action=trim(w_act(k)), position="append", status="old", iostat=ios)
        else if (trim(w_acc(k)) == "DIRECT") then
          open (w_unit(k), file=trim(w_name(k)), access="direct", form=trim(w_frm(k)), recl=w_recl(k), &
                action=trim(w_act(k)), status="old", iostat=ios)
        else
          open (w_unit(k), file=trim(w_name(k)), access="sequential", form=trim(w_frm(k)), &
                recl=w_recl(k), action=trim(w_act(k)), position="append", status="old", iostat=ios)
        end if
        if (ios /= 0) error stop 4
      end do
      write (6, '(a,i0,a)') "exchange: branched after hour ", hours_done, " from " // trim(old_root)

      !! commands on standard input from the command pipe, so unit 5 reads them; replies to the reply pipe,
      !! opened in the order the caller opens them
      fd = axc_open (trim(fifo_in) // c_null_char, 0_c_int)
      if (fd < 0) error stop 4
      if (axc_dup2 (int(fd, c_int), 0_c_int) /= 0) error stop 4
      call axc_close (int(fd, c_int))
      bin_in = axc_dup (0_c_int)
      bin_out = axc_open (trim(fifo_out) // c_null_char, 1_c_int)
      if (bin_in < 0 .or. bin_out < 0) error stop 4
      call reply ("@paused " // itoa(hours_done) // " " // itoa(hr_date))

      end subroutine branch

!!    --------------------------------------------------------------------
      subroutine check_units (old_root, new_root, msg)

!!    why a branch can't be made, or blank: a file AERMOD writes outside
!!    old_root (the copy at new_root doesn't have it), or an open file whose
!!    path can't be found

      character(len=*), intent(in) :: old_root, new_root
      character(len=*), intent(out) :: msg
      character(len=4096) :: mapped
      character(len=1024) :: nm
      character(len=16) :: act
      integer :: u
      integer(c_int) :: rc
      logical :: op, nd

      msg = ""
      do u = 1, unit_max
        if (u == 5) cycle
        inquire (unit=u, opened=op)
        if (.not. op) cycle
        inquire (unit=u, named=nd, name=nm, action=act)
        if (.not. nd) cycle
        rc = axc_map_path (old_root // c_null_char, new_root // c_null_char, trim(nm) // c_null_char, &
                           mapped, len(mapped, kind=c_int))
        if (rc < 0) then
          msg = "can't find the path of " // trim(nm) // " (unit " // itoa(u) // ")"
          return
        end if
        if (rc == 1 .and. trim(act) /= "READ") then
          msg = trim(nm) // " is written outside the run folder " // old_root
          return
        end if
      end do

      end subroutine check_units

!!    --------------------------------------------------------------------
      subroutine echo (n)

      integer, intent(in) :: n
      real(8), dimension(:), allocatable :: val

      allocate (val(n))
      call reply ("@send")
      call get_bytes (val, 8_c_size_t * size(val, kind=c_size_t))
      call send_array (val)

      end subroutine echo

!!    --------------------------------------------------------------------
      subroutine send_array (val)

      real(8), dimension(:), intent(in) :: val
      real(8), dimension(:), allocatable :: buf

      call reply ("@bin " // itoa(size(val)))
      if (size(val) == 0) return
      buf = val
      if (axc_write (bin_out, buf, 8_c_size_t * size(buf, kind=c_size_t)) /= 0) error stop 3

      end subroutine send_array

!!    --------------------------------------------------------------------
      subroutine get_bytes (val, nbytes)

      real(8), dimension(:), intent(inout) :: val
      integer(c_size_t), intent(in) :: nbytes

      if (nbytes == 0) return
      if (axc_read (bin_in, val, nbytes) /= 0) error stop 3

      end subroutine get_bytes

!!    --------------------------------------------------------------------
      subroutine reply (line)

      character(len=*), intent(in) :: line

      if (axc_write_line (bin_out, line, len(line, kind=c_size_t)) /= 0) error stop 3

      end subroutine reply

!!    --------------------------------------------------------------------
      function itoa (i) result (s)

      integer, intent(in) :: i
      character(len=:), allocatable :: s
      character(len=24) :: buf

      write (buf, '(i0)') i
      s = trim(buf)

      end function itoa

      end module aermod_exchange
